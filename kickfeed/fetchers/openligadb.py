"""OpenLigaDB: Spielplan für "Nächstes Spiel" und Ergebnisse für den Spielplan-Check. Kostenlos, ohne Anmeldung."""

from __future__ import annotations

from dataclasses import dataclass

from . import http
from ..text import fold
from ..timeutil import iso, parse_iso

API = "https://api.openligadb.de/getmatchdata/{league}/{season}"


@dataclass
class Fixture:
    id: str
    competition: str
    kickoff_utc: str
    home_name: str
    away_name: str
    finished: bool
    matchday: int | None = None
    home_goals: int | None = None
    away_goals: int | None = None


def final_score(match: dict) -> tuple[int | None, int | None]:
    """Endergebnis aus matchResults (resultTypeID 2 = Endergebnis, sonst das letzte Ergebnis)."""
    results = [r for r in (match.get("matchResults") or []) if isinstance(r, dict)]
    if not results or not match.get("matchIsFinished"):
        return None, None
    final = next((r for r in results if r.get("resultTypeID") == 2), None)
    if final is None:
        final = max(results, key=lambda r: r.get("resultOrderID") or 0)
    try:
        return int(final["pointsTeam1"]), int(final["pointsTeam2"])
    except (KeyError, TypeError, ValueError):
        return None, None


def parse(data: list, competition: str) -> list[Fixture]:
    out = []
    for m in data or []:
        t1, t2 = m.get("team1") or {}, m.get("team2") or {}
        when = m.get("matchDateTimeUTC") or m.get("matchDateTime")
        if not when:
            continue
        out.append(
            Fixture(
                id=f"{competition}-{m.get('matchID')}",
                competition=competition,
                kickoff_utc=iso(parse_iso(when)),
                home_name=t1.get("teamName", ""),
                away_name=t2.get("teamName", ""),
                finished=bool(m.get("matchIsFinished")),
                matchday=(m.get("group") or {}).get("groupOrderID"),
                home_goals=final_score(m)[0],
                away_goals=final_score(m)[1],
            )
        )
    return out


def match_club(team_name: str, clubs) -> str | None:
    """Ordnet einen OpenLigaDB-Teamnamen einem Verein zu (erst exakt, dann über Aliase)."""
    t = fold(team_name)
    for c in clubs:
        if c.openligadb and fold(c.openligadb) == t:
            return c.id
    for c in clubs:
        for a in sorted(c.aliases, key=len, reverse=True):
            if len(a) > 3 and fold(a) in t:
                return c.id
    return None


def fetch(source) -> list[Fixture]:
    league, season = source.raw.get("league", "bl1"), source.raw.get("season", 2026)
    resp = http.get(API.format(league=league, season=season), check_robots=False)
    return parse(resp.json(), "Bundesliga" if league == "bl1" else league)
