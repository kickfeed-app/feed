import json
from datetime import datetime, timedelta, timezone

import pytest

from kickfeed import config, db
from kickfeed.players import Index, make_player

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

TEST_PLAYERS = [
    ("Lukas Brandt", "svw"),
    ("Tom Keller", "fcb"),
    ("Jonas Weber", "bvb"),
    ("Jan Schulz", "m05"),
    ("Tim Schulz", "s04"),
    ("Manuel Neuer", "fcb"),
    ("Matthijs de Ligt", "fcb"),
]


@pytest.fixture
def rules():
    return config.load_rules()


@pytest.fixture
def clubs():
    return config.load_clubs()


@pytest.fixture
def players():
    return [make_player(n, c) for n, c in TEST_PLAYERS]


@pytest.fixture
def index(clubs, players):
    return Index(clubs, players)


@pytest.fixture
def conn(tmp_path, players):
    c = db.connect(tmp_path / "test.db")
    for p in players:
        c.execute(
            "INSERT INTO players(id, name, club_id, aliases, source, updated_at) VALUES(?,?,?,?,?,?)",
            (p.id, p.name, p.club_id, json.dumps(p.aliases), "fixture", "2026-11-29T00:00:00Z"),
        )
    yield c
    c.close()


def hours_ago(h: float) -> str:
    return (NOW - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
