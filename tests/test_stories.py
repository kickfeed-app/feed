"""Neu / Update / Duplikat / aufgewärmt und die Symbole der Statusleiter."""

from kickfeed import stories
from kickfeed.extract import analyze
from kickfeed.fetchers import RawItem
from kickfeed.pipeline import store_items

from .conftest import NOW, hours_ago


def feed(conn, index, rules, title, h, source="sport1", hint=None):
    n = conn.execute("SELECT COUNT(*) FROM raw_items").fetchone()[0]
    url = f"https://example.org/{n}"
    store_items(conn, [RawItem(source, url, url, title, "", hours_ago(h), hint)], NOW, 30)
    item = conn.execute("SELECT * FROM raw_items WHERE external_id = ?", (url,)).fetchone()
    a = analyze(title, "", index, rules, hint)
    assert a.decision == "relevant", a.reason
    f = a.findings[0]
    return stories.apply(conn, item, f, rules, index.players[f.player_id].name if f.player_id else "trainer", NOW)


def story(conn, player_id):
    return conn.execute("SELECT * FROM stories WHERE player_id = ? ORDER BY updated_at DESC", (player_id,)).fetchone()


def test_injury_then_progress_is_update_with_up_arrows(conn, index, rules):
    assert feed(conn, index, rules, "Lukas Brandt: Muskelfaserriss", 100) == "neu"
    assert story(conn, "svw-lukas-brandt")["symbol"] == "↓"
    assert feed(conn, index, rules, "Lukas Brandt im Lauftraining", 50) == "update"
    assert story(conn, "svw-lukas-brandt")["symbol"] == "↑"
    assert feed(conn, index, rules, "Lukas Brandt zurück im Mannschaftstraining", 10) == "update"
    s = story(conn, "svw-lukas-brandt")
    assert s["symbol"] == "↑" and s["ladder_status"] == "mannschaftstraining" and not s["closed"]
    events = conn.execute("SELECT COUNT(*) FROM story_events WHERE story_id = ?", (s["id"],)).fetchone()[0]
    assert events == 3


def test_duplicate_does_not_bump(conn, index, rules):
    feed(conn, index, rules, "Tom Keller muss operiert werden", 10)
    before = story(conn, "fcb-tom-keller")["updated_at"]
    assert feed(conn, index, rules, "Keller fällt nach OP wochenlang aus", 5) == "duplikat"
    s = story(conn, "fcb-tom-keller")
    assert s["updated_at"] == before
    n = conn.execute("SELECT COUNT(*) FROM story_sources WHERE story_id = ?", (s["id"],)).fetchone()[0]
    assert n == 2


def test_negated_progress_is_down(conn, index, rules):
    feed(conn, index, rules, "Jonas Weber nicht im Mannschaftstraining", 5)
    s = story(conn, "bvb-jonas-weber")
    assert s["symbol"] == "↓" and s["ladder_status"] is None


def test_speculation_does_not_move_ladder(conn, index, rules):
    feed(conn, index, rules, "Lukas Brandt fällt aus", 50)
    assert feed(conn, index, rules, "Könnte Lukas Brandt am Samstag wieder im Kader stehen?", 10) == "update"
    s = story(conn, "svw-lukas-brandt")
    # vermutete Rückkehr = ↑ (gute Tendenz), Statusleiter bleibt aber bei "ausfall"
    assert s["symbol"] == "↑" and s["ladder_status"] == "ausfall" and not s["closed"]


def test_kader_closes_story_and_new_injury_creates_new_story(conn, index, rules):
    feed(conn, index, rules, "Lukas Brandt fällt aus", 200)
    feed(conn, index, rules, "Lukas Brandt zurück im Kader", 100)
    closed = story(conn, "svw-lukas-brandt")
    assert closed["closed"] == 1
    assert feed(conn, index, rules, "Lukas Brandt wieder verletzt", 5) == "neu"
    assert conn.execute("SELECT COUNT(*) FROM stories WHERE player_id = 'svw-lukas-brandt'").fetchone()[0] == 2
    assert story(conn, "svw-lukas-brandt")["symbol"] == "↓"


def test_old_news_is_ignored(conn, index, rules):
    feed(conn, index, rules, "Lukas Brandt fällt aus", 100)
    feed(conn, index, rules, "Lukas Brandt zurück im Mannschaftstraining", 10)
    # Spät eingetroffene, ältere Meldung darf den Stand nicht zurücksetzen
    assert feed(conn, index, rules, "Lukas Brandt im Lauftraining", 50) == "aufgewaermt"
    assert story(conn, "svw-lukas-brandt")["ladder_status"] == "mannschaftstraining"


def test_archive(conn, index, rules):
    feed(conn, index, rules, "Tom Keller fällt aus", 24 * 20)
    assert stories.archive_old(conn, rules, NOW) == 1


def test_compute_symbol_same_level_is_none(rules):
    from kickfeed.extract import Finding
    f = Finding("lauftraining", "verfuegbarkeit", "x", "svw")
    assert stories.compute_symbol(f, "lauftraining", rules) is None
    assert stories.compute_symbol(f, "mannschaftstraining", rules) == "↓"
    assert stories.compute_symbol(f, "ausfall", rules) == "↑"


def test_speculation_does_not_downgrade_confirmed_suspension(conn, index, rules):
    assert feed(conn, index, rules, "Tom Keller sieht Rot nach Blackout", 20) == "neu"
    assert feed(conn, index, rules, "FC Bayern: Welche Sperre Tom Keller jetzt droht", 18) == "duplikat"
    s = story(conn, "fcb-tom-keller")
    assert s["symbol"] == "↓" and not s["speculative"] and s["status"] == "sperre"


def test_general_injury_is_verletzt_not_absence(conn, index, rules):
    from kickfeed.extract import analyze
    assert analyze("Tom Keller hat sich verletzt", "", index, rules).findings[0].status == "verletzt"
    assert analyze("Tom Keller fällt verletzt aus", "", index, rules).findings[0].status == "ausfall"
    assert analyze("Tom Keller: Muskelfaserriss!", "", index, rules).findings[0].status == "ausfall"


def test_injured_sub_then_general_injury_is_duplicate(conn, index, rules):
    # Korrektur #5: erst "verletzt ausgewechselt", dann Artikel "hat sich verletzt" -> nichts Neues
    assert feed(conn, index, rules, "Tom Keller muss verletzt ausgewechselt werden", 5) == "neu"
    assert feed(conn, index, rules, "Nächster Schock: Tom Keller hat sich verletzt", 4) == "duplikat"
    s = story(conn, "fcb-tom-keller")
    assert s["status"] == "verletzt_ausgewechselt"
    assert feed(conn, index, rules, "Tom Keller fällt zwei Wochen aus", 2) == "update"
    assert story(conn, "fcb-tom-keller")["status"] == "ausfall"


def test_speculative_negative_stays_unclear(conn, index, rules):
    feed(conn, index, rules, "Könnte Lukas Brandt am Samstag ausfallen?", 5)
    assert story(conn, "svw-lukas-brandt")["symbol"] == "?"
