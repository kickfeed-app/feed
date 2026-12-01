"""Startelf aus Vereins-Posts: Bildbeschreibung lesen, Ersatzbank ignorieren, eine Vereinskarte."""

import json

import pytest

from kickfeed import config, db, lineup, site, corrections
from kickfeed.fetchers import RawItem, bluesky
from kickfeed.pipeline import process, store_items
from kickfeed.players import Index, make_player

from .conftest import NOW, hours_ago

XI = ["Lukas Brandt", "Felix Hartmann", "Ole Jansen", "Nico Berger", "Jonas Wagner", "Leon Richter-Maas",
      "Emil Sander", "Tobias Kuhn", "Henrik Mohr", "Fabian Ries", "Malte Ostendorf"]
BENCH = ["Arne Lindner"]


@pytest.fixture
def lplayers():
    return [make_player(n, "svw") for n in XI + BENCH]


@pytest.fixture
def lconn(tmp_path, lplayers):
    c = db.connect(tmp_path / "l.db")
    for p in lplayers:
        c.execute("INSERT INTO players(id, name, club_id, aliases, source, updated_at) VALUES(?,?,?,?,?,?)",
                  (p.id, p.name, p.club_id, json.dumps(p.aliases), "fixture", "x"))
    yield c
    c.close()


@pytest.fixture
def lindex(clubs, lplayers):
    return Index(clubs, lplayers)


def post_body():
    alt = "Aufstellungsgrafik. Startelf: " + ", ".join(XI) + ". Bank: " + ", ".join(BENCH)
    return f"So starten wir gegen Gladbach! 💚\n\n{bluesky.ALT_MARK} {alt}"


def test_image_alts_from_bluesky_post():
    post = {"embed": {"$type": "app.bsky.embed.images#view", "images": [{"alt": "Startelf: A, B"}]}}
    assert bluesky.image_alts(post) == ["Startelf: A, B"]


def test_detect_lineup_ignores_bench(lindex, rules):
    lu = lineup.detect("So starten wir gegen Gladbach!", post_body(), lindex, rules, "svw")
    assert lu and lu.club_id == "svw" and len(lu.player_ids) == 11
    assert "svw-arne-lindner" not in lu.player_ids


def test_no_lineup_without_enough_players(lindex, rules):
    assert lineup.detect("Unsere Startelf", "Startelf mit Lukas Brandt und Ole Jansen", lindex, rules, "svw") is None


def test_lineup_card_and_returner(lconn, lindex, rules, clubs, lplayers, tmp_path):
    srcs = config.load_sources()
    store_items(lconn, [RawItem("sport1", "u0", "https://www.sport1.de/u0", "Lukas Brandt fällt aus", "",
                                hours_ago(100))], NOW, 30)
    store_items(lconn, [RawItem("bsky_werder", "at://1", "https://bsky.app/profile/werder.de/post/1",
                                "So starten wir gegen Gladbach!", post_body(), hours_ago(2), "svw")], NOW, 30)
    process(lconn, lindex, rules, srcs, NOW)
    card = lconn.execute("SELECT * FROM stories WHERE status = 'startelf'").fetchone()
    assert card and card["club_id"] == "svw"
    brandt = lconn.execute("SELECT * FROM stories WHERE player_id = 'svw-lukas-brandt'").fetchone()
    assert brandt["status"] == "kader" and brandt["symbol"] == "↑"
    names = {p.id: p.name for p in lplayers}
    html = site.build(lconn, clubs, srcs, rules, corrections.Overrides(), names, NOW, tmp_path / "s").read_text()
    assert "Werder Bremen</span> <span class=\"sep\">·</span> <span class=\"status\">Startelf" in html
    assert "Aufstellung" in html and "Malte Ostendorf" in html and "Arne Lindner" not in html


def test_cup_lineup_is_ignored(conn, index, rules):
    # VfB-Spiegel 12/2026: Startelf fürs DFB-Pokal-Spiel landete als Startelf-Karte
    from kickfeed import config
    from kickfeed.fetchers import RawItem
    from kickfeed.pipeline import process, store_items
    from .conftest import NOW, hours_ago
    names = ", ".join(p.name for p in index.players.values() if p.club_id == "fcb")
    store_items(conn, [RawItem("sport1", "c1", "https://www.sport1.de/c1",
                               "Das ist unsere Aufstellung für das DFB-Pokal-Heimspiel", f"Startelf: {names}",
                               hours_ago(2), "fcb")], NOW, 30)
    counts = process(conn, index, rules, config.load_sources(), NOW)
    assert counts.get("irrelevant") == 1
    assert conn.execute("SELECT COUNT(*) FROM stories").fetchone()[0] == 0
