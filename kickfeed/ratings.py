"""Spielplan-Check (Teamrating): Wie vielversprechend sind die nächsten drei Bundesligaspiele eines Teams?

Idee: Andi (02.12.2026). Alles wird aus Spielplan und Ergebnissen von OpenLigaDB selbst berechnet.

Stärke eines Teams (0 bis 1) = halb Tabelle, halb Form:
- Tabelle: Punkte pro Spiel / 3 (statt Tabellenplatz, damit Abstände zählen)
- Form: Punkte aus den letzten 5 Spielen / maximal mögliche Punkte
Pro Spiel: eigene Stärke - Stärke des Gegners, plus Heimvorteil (Heim +, Auswärts -).
Rating: Schnitt der nächsten drei Spiele, umgerechnet auf 1 bis 10 (5,5 = ausgeglichen).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .timeutil import iso

FORM_GAMES = 5
NEXT_GAMES = 3
HOME_BONUS = 0.05          # ca. ein Drittel des typischen Heimvorteils in Punkten pro Spiel
SCALE = 7.5                # Schnitt -0,6 ... +0,6 -> Rating 1 ... 10
TABLE_WEIGHT = 0.5         # Rest = Form


@dataclass
class TeamStats:
    club_id: str
    games: int = 0
    points: int = 0
    goals_for: int = 0
    goals_against: int = 0
    results: list[str] = field(default_factory=list)   # "S", "U", "N" in zeitlicher Reihenfolge
    rank: int = 0

    @property
    def diff(self) -> int:
        return self.goals_for - self.goals_against

    @property
    def form(self) -> list[str]:
        return self.results[-FORM_GAMES:]

    @property
    def strength(self) -> float:
        if not self.games:
            return 0.5
        table = self.points / self.games / 3
        recent = self.form
        form = sum({"S": 3, "U": 1}.get(r, 0) for r in recent) / (3 * len(recent))
        return TABLE_WEIGHT * table + (1 - TABLE_WEIGHT) * form


def standings(conn, club_ids) -> dict[str, TeamStats]:
    """Tabelle aus allen beendeten Bundesligaspielen mit Ergebnis."""
    stats = {c: TeamStats(c) for c in club_ids}
    rows = conn.execute(
        """SELECT home_club, away_club, home_goals, away_goals FROM fixtures
           WHERE competition = 'Bundesliga' AND finished = 1 AND home_goals IS NOT NULL AND away_goals IS NOT NULL
           ORDER BY kickoff_utc""").fetchall()
    for r in rows:
        h, a = r["home_club"], r["away_club"]
        if h not in stats or a not in stats:
            continue
        hg, ag = r["home_goals"], r["away_goals"]
        for club, gf, ga in ((h, hg, ag), (a, ag, hg)):
            t = stats[club]
            t.games += 1
            t.goals_for += gf
            t.goals_against += ga
            res = "S" if gf > ga else "U" if gf == ga else "N"
            t.points += {"S": 3, "U": 1}.get(res, 0)
            t.results.append(res)
    order = sorted(stats.values(), key=lambda t: (-t.points, -t.diff, -t.goals_for, t.club_id))
    for i, t in enumerate(order, 1):
        t.rank = i
    return stats


def _scale(value: float) -> float:
    return round(min(10.0, max(1.0, 5.5 + value * SCALE)), 1)


def team_ratings(conn, clubs, now: datetime) -> list[dict]:
    """Rangliste aller Vereine nach Rating, mit den nächsten drei Gegnern."""
    by_id = {c.id: c for c in clubs}
    stats = standings(conn, by_id)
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
            value = own.strength - opp.strength + (HOME_BONUS if home else -HOME_BONUS)
            games.append({
                "opp": by_id[opp_id].name, "opp_short": opp_id.upper(), "opp_color": by_id[opp_id].color,
                "home": home, "matchday": r["matchday"], "opp_rank": opp.rank, "value": value,
                "rating": _scale(value),
            })
        if not games:
            continue
        avg = sum(g["value"] for g in games) / len(games)
        out.append({
            "club_id": c.id, "name": c.name, "color": c.color, "rank": own.rank, "points": own.points,
            "games_played": own.games, "form": own.form, "strength": round(own.strength, 3),
            "rating": _scale(avg), "next": games,
        })
    out.sort(key=lambda t: (-t["rating"], t["rank"]))
    return out


def level(rating: float) -> str:
    """Ampel für die Anzeige."""
    return "gut" if rating >= 6.5 else "schwer" if rating < 4.5 else "mittel"
