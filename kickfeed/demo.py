"""Vorschau mit erfundenen Beispieldaten (fiktive Spieler), um Aussehen und Logik zu prüfen.

Die Spieler sind ausgedacht, damit keine falschen Verletzungsmeldungen über echte Personen entstehen.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from . import db, pipeline
from .fetchers import RawItem
from .fetchers.openligadb import Fixture
from .players import make_player
from .timeutil import iso, now_utc

DEMO_PLAYERS = {
    "svw": ["Lukas Brandt", "Ole Hansen", "Max Fischer", "Jannik Vogt"],
    "fcb": ["Tom Keller", "Luca Ferreira"],
    "bvb": ["Jonas Weber", "Mats Lindqvist"],
    "rbl": ["Noah Petersen"],
    "scf": ["Ben Hofmann"],
    "fcu": ["Elias Roth"],
    "fca": ["Felix Brunner"],
    "koe": ["Paul Neumann"],
    "m05": ["Jan Schulz"],
    "s04": ["Tim Schulz"],
}


def _items(now: datetime) -> list[RawItem]:
    h = lambda hours: iso(now - timedelta(hours=hours))  # noqa: E731
    s1 = "sport1"
    u = "https://www.sport1.de/news/fussball/bundesliga/demo/"
    return [
        RawItem(s1, u + "1", u + "1", "Muskelfaserriss: Werder muss wochenlang auf Lukas Brandt verzichten", "", h(140)),
        RawItem(s1, u + "2", u + "2", "Werder: Lukas Brandt erstmals wieder im Lauftraining", "", h(70)),
        RawItem(s1, u + "3", u + "3", "Werder-Profi Lukas Brandt zurück im Mannschaftstraining", "", h(26)),
        RawItem("bsky_werder", "at://demo/1", "https://bsky.app/profile/werder.de/post/demo1",
                "Unser Kader für Frankfurt", "Im Kader: Ole Hansen, Max Fischer, Jannik Vogt und endlich wieder Lukas Brandt 💚", h(2), "svw"),
        RawItem(s1, u + "4", u + "4", "FC Bayern: Tom Keller muss am Knie operiert werden", "", h(5)),
        RawItem(s1, u + "5", u + "5", "Bayern-Schock: Keller fällt nach OP drei Monate aus", "", h(4)),
        RawItem(s1, u + "6", u + "6", "BVB: Jonas Weber weiterhin nicht im Mannschaftstraining", "", h(9)),
        RawItem(s1, u + "7", u + "7", "Leipzig bangt: Könnte Noah Petersen gegen Bayern ausfallen?", "", h(12)),
        RawItem(s1, u + "8", u + "8", "Gelbsperre: Freiburg muss am Samstag auf Ben Hofmann verzichten", "", h(20)),
        RawItem(s1, u + "9", u + "9", "Union Berlin: Elias Roth wechselt im Winter zum HSV", "", h(30)),
        RawItem(s1, u + "10", u + "10", "Kreuzbandriss! Saison-Aus für Augsburgs Felix Brunner", "", h(33)),
        RawItem(s1, u + "11", u + "11", "Köln: Paul Neumann läuft wieder", "", h(15)),
        RawItem(s1, u + "12", u + "12", "Mainz 05 trennt sich von Trainer", "", h(48)),
        RawItem(s1, u + "13", u + "13", "Stadionumbau: Schalke plant neue Nordtribüne", "", h(6)),
        RawItem(s1, u + "14", u + "14", "Schulz fällt aus", "", h(3)),     # mehrdeutig -> wird nicht geraten
    ]


def _fixtures(now: datetime) -> list[Fixture]:
    # Nächster Samstag 15:30 deutscher Zeit (14:30 UTC im Winter)
    days = (5 - now.weekday()) % 7 or 7
    sat = (now + timedelta(days=days)).replace(hour=14, minute=30, second=0, microsecond=0)
    pairs = [("Werder Bremen", "FC Bayern München"), ("Borussia Dortmund", "RB Leipzig"),
             ("SC Freiburg", "1. FC Köln"), ("FC Augsburg", "1. FC Union Berlin"),
             ("1. FSV Mainz 05", "FC Schalke 04")]
    out = []
    for i, (home, away) in enumerate(pairs):
        kick = sat if i < 4 else sat + timedelta(hours=3)
        out.append(Fixture(f"demo-{i}", "Bundesliga", iso(kick), home, away, False))
    return out


def build(out_dir: Path, db_path: Path) -> dict:
    if db_path.exists():
        db_path.unlink()
    now = now_utc()
    conn = db.connect(db_path)
    for club, names in DEMO_PLAYERS.items():
        for n in names:
            p = make_player(n, club)
            conn.execute(
                "INSERT INTO players(id, name, club_id, aliases, source, updated_at) VALUES(?,?,?,?,?,?)",
                (p.id, p.name, p.club_id, json.dumps(p.aliases), "fixture", iso(now)),
            )
    from . import config
    clubs = config.load_clubs()
    pipeline.store_items(conn, _items(now), now, max_age_days=30)
    pipeline.store_fixtures(conn, _fixtures(now), clubs)
    for sid in ("sport1", "bsky_werder", "bsky_freiburg", "bsky_mainz", "openligadb"):
        pipeline._health(conn, sid, now, True, 10, 1)
    conn.commit()
    conn.close()
    return pipeline.run(db_path, out_dir, fetch=False, now=now, demo=True)
