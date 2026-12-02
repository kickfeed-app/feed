"""Spielzeile: spielbezogene Meldungen ("fraglich") zeigen das Spiel, für das sie galten."""

from datetime import datetime, timedelta, timezone

from kickfeed import site

NOW = datetime(2026, 11, 29, 13, 0, tzinfo=timezone.utc)


def add_fixtures(conn):
    rows = [
        ("1", "Bundesliga", "2026-11-27T19:30:00Z", "svw", "bmg", "Werder Bremen", "Borussia Mönchengladbach", 1),
        ("2", "Bundesliga", "2026-12-05T17:30:00Z", "sge", "svw", "Eintracht Frankfurt", "Werder Bremen", 0),
    ]
    conn.executemany("INSERT INTO fixtures(id, competition, kickoff_utc, home_club, away_club, home_name, away_name, finished) "
                     "VALUES(?,?,?,?,?,?,?,?)", rows)


def test_questionable_refers_to_match_after_the_news(conn, clubs):
    add_fixtures(conn)
    club_map = {c.id: c for c in clubs}
    info_at = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    label, text, past, hide = site.match_info(conn, "fraglich", "svw", info_at, club_map, NOW)
    assert label == "Betraf" and "Mönchengladbach" in text and past and not hide


def test_past_match_card_disappears_after_two_days(conn, clubs):
    add_fixtures(conn)
    club_map = {c.id: c for c in clubs}
    info_at = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    *_, hide = site.match_info(conn, "fraglich", "svw", info_at, club_map, NOW + timedelta(days=1))
    assert hide


def test_questionable_before_upcoming_match(conn, clubs):
    add_fixtures(conn)
    club_map = {c.id: c for c in clubs}
    info_at = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
    label, text, past, _ = site.match_info(conn, "fraglich", "svw", info_at, club_map, NOW)
    assert label == "Für das Spiel" and "Frankfurt" in text and not past


def test_injury_shows_next_match(conn, clubs):
    add_fixtures(conn)
    club_map = {c.id: c for c in clubs}
    info_at = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
    label, text, past, _ = site.match_info(conn, "ausfall", "svw", info_at, club_map, NOW)
    assert label == "Nächstes Spiel" and "Frankfurt" in text and not past
