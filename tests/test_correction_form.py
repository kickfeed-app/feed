"""Korrektur-Formular: Issue lesen, prüfen, in korrekturen.yaml eintragen, nur für Admins."""

import json
from datetime import date

import yaml

from kickfeed import config, correction_form, corrections, site
from kickfeed.fetchers import RawItem
from kickfeed.pipeline import process, store_items

from .conftest import NOW, hours_ago

YAML_START = """# Kommentar oben bleibt erhalten
korrekturen: []
"""


def body(story, falsch, richtig="", grund=""):
    return (f"### Story-ID\n\n{story}\n\n### Aktuell im Feed\n\n↓ Tom Keller · Fällt aus\n\n"
            f"### Was ist falsch?\n\n{falsch}\n\n### Was ist richtig?\n\n{richtig or '_No response_'}\n\n"
            f"### Kommentar (optional)\n\n{grund or '_No response_'}")


def setup_story(conn, index, rules):
    store_items(conn, [RawItem("sport1", "u1", "https://www.sport1.de/u1",
                               "Tom Keller fällt mit Muskelfaserriss aus", "", hours_ago(3))], NOW, 30)
    process(conn, index, rules, config.load_sources(), NOW)
    return conn.execute("SELECT id FROM stories").fetchone()["id"]


def test_parse_body():
    f = correction_form.parse_body(body("abc", "Symbol ist falsch", "gut"))
    assert f["story"] == "abc" and f["falsch"] == "Symbol ist falsch" and f["richtig"] == "gut" and f["grund"] == ""


def test_symbol_words_and_status_labels(conn, index, rules):
    sid = setup_story(conn, index, rules)
    r = correction_form.build_entry(correction_form.parse_body(body(sid, "Symbol ist falsch", "unklar")),
                                    conn, rules, date(2026, 11, 29))
    assert r.ok and r.entry["richtig"] == "?"
    r = correction_form.build_entry(correction_form.parse_body(body(sid, "Status ist falsch", "Mannschaftstraining")),
                                    conn, rules, date(2026, 11, 29))
    assert r.ok and r.entry["richtig"] == "mannschaftstraining"


def test_wrong_inputs_are_explained(conn, index, rules):
    sid = setup_story(conn, index, rules)
    r = correction_form.build_entry(correction_form.parse_body(body("gibtsnicht", "Symbol ist falsch", "↑")),
                                    conn, rules, date(2026, 11, 29))
    assert not r.ok and "gibt es nicht" in r.message
    r = correction_form.build_entry(correction_form.parse_body(body(sid, "Symbol ist falsch", "super")),
                                    conn, rules, date(2026, 11, 29))
    assert not r.ok and "verstehe ich nicht" in r.message


def test_run_appends_and_feed_uses_it(conn, index, rules, clubs, players, tmp_path):
    sid = setup_story(conn, index, rules)
    ypath = tmp_path / "korrekturen.yaml"
    ypath.write_text(YAML_START, encoding="utf-8")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"issue": {"author_association": "OWNER", "number": 3,
                                           "body": body(sid, "Nicht relevant (ausblenden)", grund="Werbetext")}}))
    res = correction_form.run(str(event), conn, rules, ypath, tmp_path / "res.json", date(2026, 11, 29))
    assert res.ok and "Übernommen" in res.message
    text = ypath.read_text(encoding="utf-8")
    assert text.startswith("# Kommentar oben bleibt erhalten")
    entries = yaml.safe_load(text)["korrekturen"]
    assert entries == [{"story": sid, "falsch": "nicht_relevant", "meldung_id": 1, "grund": "Werbetext",
                        "datum": "2026-11-29"}]      # meldung_id: die KI lernt mit dieser Meldung
    ov = corrections.load(conn, entries, NOW)
    assert sid in ov.hidden and not ov.problems


def test_second_correction_is_appended(tmp_path):
    ypath = tmp_path / "k.yaml"
    ypath.write_text(YAML_START, encoding="utf-8")
    correction_form.append(ypath, {"story": "a", "falsch": "loeschen", "grund": "x", "datum": "2026-11-29"})
    correction_form.append(ypath, {"story": "b", "falsch": "symbol", "richtig": "↑", "grund": "y", "datum": "2026-11-29"})
    assert [e["story"] for e in yaml.safe_load(ypath.read_text())["korrekturen"]] == ["a", "b"]


def test_only_admins(conn, index, rules, tmp_path):
    sid = setup_story(conn, index, rules)
    ypath = tmp_path / "k.yaml"
    ypath.write_text(YAML_START, encoding="utf-8")
    event = tmp_path / "e.json"
    event.write_text(json.dumps({"issue": {"author_association": "NONE", "body": body(sid, "Komplett falsch (löschen)")}}))
    res = correction_form.run(str(event), conn, rules, ypath, tmp_path / "r.json", date(2026, 11, 29))
    assert not res.ok and ypath.read_text() == YAML_START


def test_fix_link_on_card(conn, index, rules, clubs, players, tmp_path):
    setup_story(conn, index, rules)
    names = {p.id: p.name for p in players}
    html = site.build(conn, clubs, config.load_sources(), rules, corrections.Overrides(), names, NOW,
                      tmp_path / "s").read_text()
    assert "issues/new?template=korrektur.yml" in html and "✎ Korrigieren" in html


def test_private_org_member_is_admin_via_permission():
    issue = {"author_association": "NONE", "user": {"login": "andi-kallmeier"}}
    assert correction_form.is_admin(issue, lambda u: "admin")
    assert not correction_form.is_admin(issue, lambda u: "read")
    assert not correction_form.is_admin(issue, None)


def test_footer_is_cut_off():
    b = body("abc", "Symbol ist falsch", "→", grund="schon bekannt") + "\n\n---\n\n_Generated by [Claude Code](https://claude.ai/code)_"
    assert correction_form.parse_body(b)["grund"] == "schon bekannt"


def test_unknown_status_becomes_own_label(conn, index, rules, clubs, players, tmp_path):
    # Korrektur #6: "Michael Olise vor Kaderrückkehr" -> Anzeige "Vor Kaderrückkehr"
    sid = setup_story(conn, index, rules)
    r = correction_form.build_entry(correction_form.parse_body(body(sid, "Status ist falsch", "Tom Keller vor Kaderrückkehr")),
                                    conn, rules, date(2026, 11, 30))
    assert r.ok and r.entry["falsch"] == "anzeige" and r.entry["richtig"] == "Vor Kaderrückkehr"
    ov = corrections.load(conn, [r.entry], NOW)
    names = {p.id: p.name for p in players}
    html = site.build(conn, clubs, config.load_sources(), rules, ov, names, NOW, tmp_path / "s").read_text()
    assert "Vor Kaderrückkehr" in html


def test_speculative_return_label(rules):
    assert site.status_label("kader", False, True, rules) == "Vor Kaderrückkehr"
    assert site.status_label("kader", False, False, rules) == "Im Kader"


def test_explanation_is_not_taken_as_card_text(conn, index, rules):
    # Potulski #7 (12/2026): ein erklärender Satz wurde wörtlich zum Kartentitel
    sid = setup_story(conn, index, rules)
    for falsch in ("Status ist falsch", "Detailzeile ist falsch"):
        r = correction_form.build_entry(correction_form.parse_body(body(
            sid, falsch, "Tom Keller hat eine schwere Oberschenkelverletzung. Oberschenkelprobleme ist untertrieben.")),
            conn, rules, date(2026, 12, 1))
        assert not r.ok and "kurzen Text" in r.message


def test_detail_correction_keeps_label(conn, index, rules, clubs, players, tmp_path):
    sid = setup_story(conn, index, rules)
    r = correction_form.build_entry(correction_form.parse_body(body(
        sid, "Detailzeile ist falsch", "Schwere Oberschenkelverletzung · längere Zeit")), conn, rules, date(2026, 12, 1))
    assert r.ok and r.entry["falsch"] == "detail"
    ov = corrections.load(conn, [r.entry], NOW)
    assert ov.detail[sid] == "Schwere Oberschenkelverletzung · längere Zeit"
    names = {p.id: p.name for p in players}
    html = site.build(conn, clubs, config.load_sources(), rules, ov, names, NOW, tmp_path / "s").read_text()
    assert "Schwere Oberschenkelverletzung · längere Zeit" in html and "Fällt aus" in html
