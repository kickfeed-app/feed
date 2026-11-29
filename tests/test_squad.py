"""Kaderlisten: eine Vereinskarte statt vieler Einzelkarten, Rückkehrer behalten ihre Karte."""

import json

import pytest

from kickfeed import config, corrections, db, site
from kickfeed.fetchers import RawItem
from kickfeed.pipeline import PROCESSING_VERSION, process, reset_processing, store_items
from kickfeed.players import Index, make_player

from .conftest import NOW, hours_ago

SQUAD = [("Lukas Brandt", "svw"), ("Felix Hartmann", "svw"), ("Ole Jansen", "svw"),
         ("Nico Berger", "svw"), ("Tom Keller", "fcb")]


@pytest.fixture
def squad_players():
    return [make_player(n, c) for n, c in SQUAD]


@pytest.fixture
def sconn(tmp_path, squad_players):
    c = db.connect(tmp_path / "squad.db")
    for p in squad_players:
        c.execute(
            "INSERT INTO players(id, name, club_id, aliases, source, updated_at) VALUES(?,?,?,?,?,?)",
            (p.id, p.name, p.club_id, json.dumps(p.aliases), "fixture", "2026-11-29T00:00:00Z"),
        )
    yield c
    c.close()


@pytest.fixture
def sindex(clubs, squad_players):
    return Index(clubs, squad_players)


def post(conn, index, rules, text, h, source="bsky_werder", hint="svw"):
    n = conn.execute("SELECT COUNT(*) FROM raw_items").fetchone()[0]
    url = f"https://bsky.app/profile/werder.de/post/{n}"
    store_items(conn, [RawItem(source, url, url, text, "", hours_ago(h), hint)], NOW, 30)
    return process(conn, index, rules, config.load_sources(), NOW)


def cards(conn):
    return conn.execute("SELECT * FROM stories ORDER BY updated_at DESC").fetchall()


def test_squad_post_becomes_one_club_card(sconn, sindex, rules):
    post(sconn, sindex, rules, "Im Kader gegen Frankfurt: Felix Hartmann, Ole Jansen, Nico Berger und Lukas Brandt", 5)
    rows = cards(sconn)
    assert len(rows) == 1
    assert rows[0]["status"] == "kaderliste" and rows[0]["player_id"] is None and rows[0]["symbol"] == "→"
    n = sconn.execute("SELECT COUNT(*) FROM story_players WHERE story_id = ?", (rows[0]["id"],)).fetchone()[0]
    assert n == 4


def test_returning_player_keeps_own_card(sconn, sindex, rules):
    post(sconn, sindex, rules, "Lukas Brandt fällt mit Muskelfaserriss aus", 100, source="sport1", hint=None)
    post(sconn, sindex, rules, "Im Kader: Felix Hartmann, Ole Jansen, Nico Berger und Lukas Brandt", 5)
    player = sconn.execute("SELECT * FROM stories WHERE player_id = 'svw-lukas-brandt'").fetchone()
    assert player["status"] == "kader" and player["symbol"] == "↑" and player["closed"] == 1
    others = sconn.execute("SELECT COUNT(*) FROM stories WHERE player_id IN "
                           "('svw-felix-hartmann','svw-ole-jansen','svw-nico-berger')").fetchone()[0]
    assert others == 0
    back = sconn.execute("SELECT player_id FROM story_players WHERE back = 1").fetchall()
    assert [r["player_id"] for r in back] == ["svw-lukas-brandt"]


def test_same_squad_again_is_duplicate_new_squad_is_update(sconn, sindex, rules):
    post(sconn, sindex, rules, "Im Kader: Felix Hartmann, Ole Jansen und Nico Berger", 30)
    c = post(sconn, sindex, rules, "Zur Erinnerung im Kader: Felix Hartmann, Ole Jansen und Nico Berger", 20)
    assert c == {"duplikat": 1}
    c = post(sconn, sindex, rules, "Im Kader: Felix Hartmann, Ole Jansen, Nico Berger und Lukas Brandt", 2)
    assert c == {"update": 1}
    assert len(cards(sconn)) == 1


def test_single_player_kader_unchanged(sconn, sindex, rules):
    post(sconn, sindex, rules, "Lukas Brandt steht wieder im Kader", 3, source="sport1", hint=None)
    rows = cards(sconn)
    assert len(rows) == 1 and rows[0]["player_id"] == "svw-lukas-brandt"


def test_reset_rebuilds_stories(sconn, sindex, rules):
    post(sconn, sindex, rules, "Im Kader: Felix Hartmann, Ole Jansen und Nico Berger", 5)
    assert reset_processing(sconn) == 1
    assert cards(sconn) == []
    process(sconn, sindex, rules, config.load_sources(), NOW)
    assert len(cards(sconn)) == 1
    assert PROCESSING_VERSION


def test_squad_card_rendered(sconn, sindex, rules, clubs, squad_players, tmp_path):
    post(sconn, sindex, rules, "Lukas Brandt fällt aus", 100, source="sport1", hint=None)
    post(sconn, sindex, rules, "Im Kader: Felix Hartmann, Ole Jansen, Nico Berger und Lukas Brandt", 5)
    names = {p.id: p.name for p in squad_players}
    page = site.build(sconn, clubs, config.load_sources(), rules, corrections.Overrides(), names, NOW,
                      tmp_path / "site")
    html = page.read_text(encoding="utf-8")
    assert "Spieltagskader (4 Spieler)" in html
    assert "Ole Jansen" in html and "zurück" in html
    assert "Im Kader: Felix Hartmann" not in html          # Original-Text wird nie angezeigt


def test_stored_aliases_follow_current_rules(tmp_path):
    from kickfeed.pipeline import load_players
    c = db.connect(tmp_path / "a.db")
    c.execute("INSERT INTO players(id, name, club_id, aliases, source, updated_at) VALUES(?,?,?,?,?,?)",
              ("fcb-lennart-karl", "Lennart Karl", "fcb", json.dumps(["Lennart Karl", "Karl"]), "wikipedia", "x"))
    p = [x for x in load_players(c) if x.id == "fcb-lennart-karl"][0]
    assert p.aliases == ["Lennart Karl"]
