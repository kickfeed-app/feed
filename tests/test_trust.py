"""Quellen mit niedrigem Vertrauen (Fanseiten): Karte erst ab zweiter unabhängiger Quelle."""

from kickfeed.config import Source
from kickfeed.fetchers import RawItem
from kickfeed.pipeline import process, store_items

from .conftest import NOW, hours_ago

SOURCES = [
    Source("fan_a", "Fanseite A", "bluesky", "erlaubt", {"vertrauen": "niedrig", "kommerziell": "nein"}),
    Source("fan_b", "Fanseite B", "bluesky", "erlaubt", {"vertrauen": "niedrig", "kommerziell": "nein"}),
    Source("sport1", "Sport1", "news_sitemap", "erlaubt", {}),
]


def add(conn, index, rules, source, uid, title, h):
    store_items(conn, [RawItem(source, uid, f"https://example.org/{uid}", title, "", hours_ago(h))], NOW, 30)
    return process(conn, index, rules, SOURCES, NOW)


def cards(conn):
    return conn.execute("SELECT status FROM stories WHERE archived = 0").fetchall()


def test_single_fan_source_waits(conn, index, rules):
    counts = add(conn, index, rules, "fan_a", "a1", "Tom Keller fällt mit Muskelfaserriss aus", 3)
    assert counts.get("wartet") == 1 and cards(conn) == []


def test_second_fan_source_confirms(conn, index, rules):
    add(conn, index, rules, "fan_a", "a1", "Tom Keller fällt mit Muskelfaserriss aus", 3)
    add(conn, index, rules, "fan_b", "b1", "Tom Keller fällt aus", 2)
    rows = cards(conn)
    assert len(rows) == 1 and rows[0]["status"] == "ausfall"
    assert conn.execute("SELECT COUNT(*) FROM story_sources").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM pending_findings").fetchone()[0] == 0


def test_same_fan_source_twice_does_not_confirm(conn, index, rules):
    add(conn, index, rules, "fan_a", "a1", "Tom Keller fällt mit Muskelfaserriss aus", 3)
    add(conn, index, rules, "fan_a", "a2", "Tom Keller fällt aus", 2)
    assert cards(conn) == []


def test_trusted_source_shows_directly_and_picks_up_waiting_fan(conn, index, rules):
    add(conn, index, rules, "fan_a", "a1", "Tom Keller fällt mit Muskelfaserriss aus", 3)
    add(conn, index, rules, "sport1", "s1", "Tom Keller fällt mit Muskelfaserriss aus", 2)
    assert len(cards(conn)) == 1
    assert conn.execute("SELECT COUNT(*) FROM story_sources").fetchone()[0] == 2


def test_fan_confirming_known_state_counts_as_source(conn, index, rules):
    add(conn, index, rules, "sport1", "s1", "Tom Keller fällt mit Muskelfaserriss aus", 3)
    counts = add(conn, index, rules, "fan_a", "a1", "Tom Keller fällt aus", 2)
    assert counts.get("duplikat") == 1


def test_commercial_switch(monkeypatch):
    monkeypatch.setenv("KICKFEED_KOMMERZIELL", "1")
    assert not SOURCES[0].allowed and SOURCES[2].allowed


def test_fan_cannot_turn_rumour_into_fact(conn, index, rules):
    add(conn, index, rules, "sport1", "s1", "Tom Keller steht wohl vor der Rückkehr in den Kader", 3)
    counts = add(conn, index, rules, "fan_a", "a1", "Tom Keller steht wieder im Kader", 2)
    assert counts.get("wartet") == 1
