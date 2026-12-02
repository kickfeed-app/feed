"""Spielplan-Check (Teamrating): Wie vielversprechend sind die nächsten drei Bundesligaspiele eines Teams?

Idee und Gewichte: Andi (02.12.2026). Alles wird aus Spielplan und Ergebnissen von OpenLigaDB selbst berechnet.

Stärke eines Teams (0 bis 1) = 40 % Tabelle + 60 % Form
- Tabelle: Punkte pro Spiel / 3 (statt Tabellenplatz, damit Abstände zählen)
- Form: Punkte aus den letzten 5 Spielen / maximal mögliche Punkte
Stärke für ein bestimmtes Spiel = halb Gesamtstärke, halb Heim- bzw. Auswärtsstärke (gleiche Formel,
nur Heim- bzw. Auswärtsspiele). So zählt ein Gegner, der zu Hause stark und auswärts schwach ist, passend.
Doppelbelastung: Wer in den 4 Tagen vor dem Spiel schon gespielt hat (Pokal, Europapokal, Englische Woche),
bekommt einen kleinen Abzug, zusätzlich mehr, wenn das Team nach solchen Wochen bisher messbar nachgelassen hat.
Pro Spiel: eigene Stärke - Stärke des Gegners, plus Heimvorteil (Heim +, Auswärts -).
Rating: gewichteter Schnitt der nächsten drei Spiele (50 % / 30 % / 20 %), umgerechnet auf 1 bis 10.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .timeutil import iso, parse_iso

FORM_GAMES = 5
NEXT_GAMES = 3
GAME_WEIGHTS = (0.5, 0.3, 0.2)   # nächstes Spiel zählt am meisten
TABLE_WEIGHT = 0.4               # Rest (60 %) = Form
VENUE_WEIGHT = 0.5               # Anteil Heim-/Auswärtsstärke an der Stärke für ein Spiel
HOME_BONUS = 0.05
SCALE = 7.5                      # Schnitt -0,6 ... +0,6 -> Rating 1 ... 10
REST_DAYS = 4                    # Spiel innerhalb von 4 Tagen davor = Doppelbelastung
FATIGUE_BASE = 0.03              # kleiner Abzug für jedes Team mit Wochenspiel
FATIGUE_MAX_EXTRA = 0.07         # Zusatzabzug für Teams, die nach Wochenspielen nachweislich nachlassen
FATIGUE_SHRINK = 4               # wenige Spiele -> Zusatzabzug wird abgeschwächt


def _strength(results: list[str], points: int, games: int) -> float | None:
    if not games:
        return None
    table = points / games / 3
    recent = results[-FORM_GAMES:]
    form = sum({"S": 3, "U": 1}.get(r, 0) for r in recent) / (3 * len(recent))
    return TABLE_WEIGHT * table + (1 - TABLE_WEIGHT) * form


@dataclass
class Record:
    games: int = 0
    points: int = 0
    results: list[str] = field(default_factory=list)

    def add(self, res: str) -> None:
        self.games += 1
        self.points += {"S": 3, "U": 1}.get(res, 0)
        self.results.append(res)


@dataclass
class TeamStats:
    club_id: str
    games: int = 0
    points: int = 0
    goals_for: int = 0
    goals_against: int = 0
    results: list[str] = field(default_factory=list)   # "S", "U", "N" in zeitlicher Reihenfolge
    rank: int = 0
    home: Record = field(default_factory=Record)
    away: Record = field(default_factory=Record)
    after_midweek: Record = field(default_factory=Record)   # Bundesligaspiele mit Spiel in den 4 Tagen davor
    rested: Record = field(default_factory=Record)

    @property
    def diff(self) -> int:
        return self.goals_for - self.goals_against

    @property
    def form(self) -> list[str]:
        return self.results[-FORM_GAMES:]

    @property
    def strength(self) -> float:
        s = _strength(self.results, self.points, self.games)
        return 0.5 if s is None else s

    def strength_at(self, home: bool) -> float:
        rec = self.home if home else self.away
        venue = _strength(rec.results, rec.points, rec.games)
        if venue is None:
            return self.strength
        return (1 - VENUE_WEIGHT) * self.strength + VENUE_WEIGHT * venue

    @property
    def fatigue_drop(self) -> float:
        """Wie stark das Team nach Wochenspielen nachlässt (Punkte pro Spiel, abgeschwächt bei wenig Daten)."""
        a, r = self.after_midweek, self.rested
        if not a.games or not r.games:
            return 0.0
        drop = r.points / r.games - a.points / a.games
        return drop * a.games / (a.games + FATIGUE_SHRINK)

    @property
    def fatigue_penalty(self) -> float:
        return FATIGUE_BASE + min(FATIGUE_MAX_EXTRA, max(0.0, self.fatigue_drop / 3))


def _all_games(conn) -> dict[str, list[datetime]]:
    """Alle Pflichtspiel-Anstöße je Verein (alle Wettbewerbe), für die Doppelbelastung."""
    out: dict[str, list[datetime]] = {}
    for r in conn.execute("SELECT home_club, away_club, kickoff_utc FROM fixtures ORDER BY kickoff_utc"):
        for club in (r["home_club"], r["away_club"]):
            if club:
                out.setdefault(club, []).append(parse_iso(r["kickoff_utc"]))
    return out


def _played_before(games: list[datetime], kickoff: datetime) -> bool:
    return any(timedelta(hours=12) < kickoff - g <= timedelta(days=REST_DAYS) for g in games)


def standings(conn, club_ids) -> dict[str, TeamStats]:
    """Tabelle aus allen beendeten Bundesligaspielen mit Ergebnis (auch getrennt nach Heim/Auswärts und
    nach Spielen mit/ohne Wochenspiel davor)."""
    stats = {c: TeamStats(c) for c in club_ids}
    schedule = _all_games(conn)
    rows = conn.execute(
        """SELECT home_club, away_club, home_goals, away_goals, kickoff_utc FROM fixtures
           WHERE competition = 'Bundesliga' AND finished = 1 AND home_goals IS NOT NULL AND away_goals IS NOT NULL
           ORDER BY kickoff_utc""").fetchall()
    for r in rows:
        h, a = r["home_club"], r["away_club"]
        if h not in stats or a not in stats:
            continue
        hg, ag = r["home_goals"], r["away_goals"]
        kickoff = parse_iso(r["kickoff_utc"])
        for club, gf, ga, at_home in ((h, hg, ag, True), (a, ag, hg, False)):
            t = stats[club]
            res = "S" if gf > ga else "U" if gf == ga else "N"
            t.games += 1
            t.goals_for += gf
            t.goals_against += ga
            t.points += {"S": 3, "U": 1}.get(res, 0)
            t.results.append(res)
            (t.home if at_home else t.away).add(res)
            (t.after_midweek if _played_before(schedule.get(club, []), kickoff) else t.rested).add(res)
    order = sorted(stats.values(), key=lambda t: (-t.points, -t.diff, -t.goals_for, t.club_id))
    for i, t in enumerate(order, 1):
        t.rank = i
    return stats


def _scale(value: float) -> float:
    return round(min(10.0, max(1.0, 5.5 + value * SCALE)), 1)


def _ppg(rec: Record) -> str:
    return f"{rec.points / rec.games:.1f}".replace(".", ",") if rec.games else "–"


def team_ratings(conn, clubs, now: datetime) -> list[dict]:
    """Rangliste aller Vereine nach Rating, mit den nächsten drei Gegnern."""
    by_id = {c.id: c for c in clubs}
    stats = standings(conn, by_id)
    schedule = _all_games(conn)
    out = []
    for c in clubs:
        own = stats[c.id]
        rows = conn.execute(
            """SELECT home_club, away_club, kickoff_utc, matchday FROM fixtures
               WHERE competition = 'Bundesliga' AND finished = 0 AND kickoff_utc > ?
                 AND (home_club = ? OR away_club = ?) ORDER BY kickoff_utc LIMIT ?""",
            (iso(now), c.id, c.id, NEXT_GAMES)).fetchall()
        games = []
        for r in rows:
            home = r["home_club"] == c.id
            opp_id = r["away_club"] if home else r["home_club"]
            opp = stats.get(opp_id)
            if opp is None:
                continue
            kickoff = parse_iso(r["kickoff_utc"])
            own_tired = _played_before(schedule.get(c.id, []), kickoff)
            opp_tired = _played_before(schedule.get(opp_id, []), kickoff)
            mine = own.strength_at(home) - (own.fatigue_penalty if own_tired else 0)
            theirs = opp.strength_at(not home) - (opp.fatigue_penalty if opp_tired else 0)
            value = mine - theirs + (HOME_BONUS if home else -HOME_BONUS)
            games.append({
                "opp": by_id[opp_id].name, "opp_short": opp_id.upper(), "opp_color": by_id[opp_id].color,
                "home": home, "matchday": r["matchday"], "opp_rank": opp.rank, "value": value,
                "rating": _scale(value), "own_tired": own_tired, "opp_tired": opp_tired,
            })
        if not games:
            continue
        weights = GAME_WEIGHTS[:len(games)]
        avg = sum(w * g["value"] for w, g in zip(weights, games)) / sum(weights)
        for w, g in zip(weights, games):
            g["weight"] = round(100 * w / sum(weights))
        out.append({
            "club_id": c.id, "name": c.name, "color": c.color, "rank": own.rank, "points": own.points,
            "games_played": own.games, "form": own.form, "strength": round(own.strength, 3),
            "home_ppg": _ppg(own.home), "away_ppg": _ppg(own.away),
            "midweek_games": own.after_midweek.games, "midweek_ppg": _ppg(own.after_midweek),
            "rested_ppg": _ppg(own.rested), "fatigue_drop": round(own.fatigue_drop, 2),
            "rating": _scale(avg), "next": games,
        })
    out.sort(key=lambda t: (-t["rating"], t["rank"]))
    return out


def fatigue_ranking(teams: list[dict], min_games: int = 2) -> list[dict]:
    """Teams, die nach Wochenspielen am stärksten nachlassen (nur mit genug Spielen)."""
    rows = [t for t in teams if t["midweek_games"] >= min_games]
    return sorted(rows, key=lambda t: -t["fatigue_drop"])


def level(rating: float) -> str:
    """Ampel für die Anzeige."""
    return "gut" if rating >= 6.5 else "schwer" if rating < 4.5 else "mittel"
