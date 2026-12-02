"""Website: Faktenzeilen statt Überschriften, Korrekturen, Notschalter für Quellen."""

from kickfeed import config, corrections, site, stories
from kickfeed.extract import analyze
from kickfeed.fetchers import RawItem
from kickfeed.pipeline import process, store_items

from .conftest import NOW, hours_ago

HEADLINE = "Bayern-Schock: Tom Keller muss nach Trainingsunfall operiert werden"


def setup(conn, index, rules):
    store_items(conn, [RawItem("sport1", "u1", "https://www.sport1.de/x", HEADLINE, "", hours_ago(3))], NOW, 30)
    process(conn, index, rules, config.load_sources(), NOW)


def render(conn, clubs, rules, tmp_path, players, ov=None, sources=None):
    ov = ov or corrections.Overrides()
    sources = sources or config.load_sources()
    names = {p.id: p.name for p in players}
    page = site.build(conn, clubs, sources, rules, ov, names, NOW, tmp_path / "site")
    return page.read_text(encoding="utf-8"), (tmp_path / "site" / "data.json").read_text(encoding="utf-8")


def test_original_headline_never_published(conn, index, rules, clubs, players, tmp_path):
    setup(conn, index, rules)
    html, data = render(conn, clubs, rules, tmp_path, players)
    assert "Tom Keller" in html and "Fällt aus" in html
    assert HEADLINE not in html and HEADLINE not in data
    assert "Selbst nachlesen" not in html and "google.com" not in html
    assert "Trainingsunfall" not in html and "Trainingsunfall" not in data


def test_correction_overrides_symbol_and_logs_error(conn, index, rules, clubs, players, tmp_path):
    setup(conn, index, rules)
    sid = conn.execute("SELECT id FROM stories").fetchone()["id"]
    ov = corrections.load(conn, [{"story": sid, "falsch": "symbol", "richtig": "?", "grund": "Test"}], NOW)
    html, _ = render(conn, clubs, rules, tmp_path, players, ov)
    assert 'sym-unclear' in html
    assert conn.execute("SELECT COUNT(*) FROM errors WHERE kind = 'manuell'").fetchone()[0] == 1
    # zweites Laden derselben Korrektur -> kein doppelter Eintrag im Fehlerprotokoll
    corrections.load(conn, [{"story": sid, "falsch": "symbol", "richtig": "?", "grund": "Test"}], NOW)
    assert conn.execute("SELECT COUNT(*) FROM errors").fetchone()[0] == 1


def test_correction_hides_story(conn, index, rules, clubs, players, tmp_path):
    setup(conn, index, rules)
    sid = conn.execute("SELECT id FROM stories").fetchone()["id"]
    ov = corrections.load(conn, [{"story": sid, "falsch": "loeschen"}], NOW)
    html, _ = render(conn, clubs, rules, tmp_path, players, ov)
    assert "Tom Keller" not in html


def test_invalid_correction_reported(conn, rules):
    ov = corrections.load(conn, [{"story": "gibt-es-nicht", "falsch": "symbol", "richtig": "↓"}], NOW)
    assert ov.problems


def test_blocked_source_disappears(conn, index, rules, clubs, players, tmp_path):
    setup(conn, index, rules)
    sources = config.load_sources()
    for s in sources:
        if s.id == "sport1":
            s.status = "gesperrt"            # Notschalter
    html, _ = render(conn, clubs, rules, tmp_path, players, sources=sources)
    assert "Tom Keller" not in html


def test_negated_label(rules):
    assert site.status_label("mannschaftstraining", True, False, rules) == "Nicht im Mannschaftstraining"
    assert site.status_label("ausfall", True, False, rules) == "Entwarnung"
    assert site.status_label("kader", False, True, rules) == "Vor Kaderrückkehr"


def test_coverage_counts(conn, index, rules, clubs, players, tmp_path):
    setup(conn, index, rules)
    cov = site.coverage(conn, clubs, config.load_sources(), NOW)
    fcb = next(r for r in cov["clubs"] if r["name"] == "FC Bayern")
    assert fcb["cards"] == 1 and fcb["updates"] == 1
    assert cov["clubs"][0]["cards"] == 0                  # Vereine ohne Karten stehen oben
    s1 = next(r for r in cov["sources"] if r["name"] == "Sport1")
    assert s1["count"] == 1 and s1["used"] == 1
    html, _ = render(conn, clubs, rules, tmp_path, players)
    assert "Abdeckung (letzte 7 Tage)" in html and "built-in method" not in html


def test_bayern_cards_have_mia_san_mia_background():
    from kickfeed import config
    from kickfeed.site import club_backgrounds
    css = str(club_backgrounds(config.load_clubs()))
    assert '.card[data-club="fcb"]' in css and "MIA%20SAN%20MIA" in css
    assert 'data-club="bvb"' in css and "@media (prefers-color-scheme: dark)" in css   # BVB: eigene Farbe dunkel
    assert 'data-club="xyz"' not in css


def test_drawn_symbols_are_valid_svg():
    import xml.etree.ElementTree as ET
    from urllib.parse import unquote
    from kickfeed.site import SYMBOL_PATHS, motto_background
    for name in SYMBOL_PATHS:
        url = motto_background("TEST", "#123456", name, "#FFFFFF")
        root = ET.fromstring(unquote(url.split(",", 1)[1]))
        assert root.find("{http://www.w3.org/2000/svg}g") is not None
