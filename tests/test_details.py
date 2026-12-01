"""Genauere Karten: Verletzungsart, Dauer, Sperrgrund, Transferart, Trainer; alte Transfers raus."""

import pytest

from kickfeed import details
from kickfeed.extract import analyze


def one(index, rules, title, body="", hint=None):
    a = analyze(title, body, index, rules, hint)
    assert a.decision == "relevant", a.reason
    return a.findings[0]


@pytest.mark.parametrize("title, detail", [
    ("Lukas Brandt fällt mit Muskelfaserriss drei Wochen aus", "Muskelfaserriss · 3 Wochen"),
    ("Tom Keller: Kreuzbandriss! Saison-Aus für den Bayern-Profi", "Kreuzbandriss · Saison-Aus"),
    ("Jonas Weber fällt wegen einer Zerrung zwei bis drei Wochen aus", "Zerrung · 2–3 Wochen"),
    ("Lukas Brandt fällt wochenlang aus", "mehrere Wochen"),
    ("Tom Keller fehlt mit einem Infekt", "Infekt"),
    ("Lukas Brandt fällt aus", ""),
    # Potulski (Mainz), 12/2026: Schwere und "längere Zeit" fehlten, "Oberschenkelprobleme" untertrieb
    ("Oberschenkelverletzung: Lukas Brandt fällt längere Zeit aus", "Oberschenkelverletzung · längere Zeit"),
    ("Schwere Oberschenkelverletzung: Lukas Brandt fällt länger aus",
     "Schwere Oberschenkelverletzung · längere Zeit"),
    ("Lukas Brandt fällt mit schwerem Kreuzbandriss aus", "Kreuzbandriss"),
    ("Lukas Brandt fällt mit einem schweren Kreuzbandriss aus", "Schwerer Kreuzbandriss"),
    ("Tom Keller fällt mit Oberschenkelproblemen aus", "Oberschenkelprobleme"),
    ("Schwere Oberschenkelverletzung: Bayern länger ohne Tom Keller",
     "Schwere Oberschenkelverletzung · längere Zeit"),
])
def test_injury_details(index, rules, title, detail):
    f = one(index, rules, title)
    assert f.status == "ausfall"
    assert f.detail == detail


def test_numbers_that_are_not_a_duration_are_ignored(index, rules):
    f = one(index, rules, "Nach drei Spielen ohne Sieg: Lukas Brandt fällt mit Zerrung aus")
    assert f.detail == "Zerrung"


def test_suspension_details(index, rules):
    f = one(index, rules, "Gelb-Rot! Tom Keller ist für ein Spiel gesperrt")
    assert f.status == "sperre" and f.detail == "Gelb-Rot · 1 Spiel"


def test_transfer_kinds(index, rules):
    assert one(index, rules, "Lukas Brandt wechselt zum FC Bayern").label == "Wechsel"
    assert one(index, rules, "Lukas Brandt wechselt zum FC Bayern").detail == "zu FC Bayern"
    assert one(index, rules, "Tom Keller wird an Werder ausgeliehen").label == "Leihe"
    f = one(index, rules, "Bericht: Lukas Brandt könnte im Sommer wechseln")
    assert f.label == "Transfergerücht" and f.speculative


@pytest.mark.parametrize("text", [
    "Gegnerinterview mit Lukas Brandt über die Gründe für seinen Wechsel",
    "Ex-Bremer Lukas Brandt spricht über seinen Wechsel nach Bayern",
    "Interview: Lukas Brandt kehrt ins Weserstadion zurück und spricht über seinen Transfer",
])
def test_old_transfers_in_interviews_are_ignored(index, rules, text):
    a = analyze(text, "", index, rules, "svw")
    assert all(f.category != "transfer" for f in a.findings)


def test_coach_details(index, rules):
    f = one(index, rules, "Mainz 05 hat Trainer Max Muster entlassen")
    assert f.status == "trainerwechsel" and f.label == "Trainer entlassen"
    f = one(index, rules, "Neuer Trainer bei Union Berlin")
    assert f.label == "Neuer Trainer"


def test_negated_has_no_details(index, rules):
    f = one(index, rules, "Entwarnung bei Lukas Brandt: kein Muskelfaserriss")
    assert f.detail == ""


def test_duration_function(rules):
    assert details.duration("fällt eine Woche aus", rules) == "1 Woche"
    assert details.duration("für zwei Spiele gesperrt", rules) == "2 Spiele"
    assert details.duration("in zwei Wochen wieder dabei", rules) == ""


def test_description_adds_details(index, rules):
    f = one(index, rules, "Bayern muss auf Tom Keller verzichten",
            "Tom Keller hat sich einen Muskelfaserriss zugezogen und fällt drei Wochen aus.")
    assert f.status == "ausfall" and f.detail == "Muskelfaserriss · 3 Wochen"


def test_description_sentence_about_someone_else_is_ignored(index, rules):
    a = analyze("Lukas Brandt trifft beim Sieg", "Trainer Müller lobte das Team. Ein Ersatzspieler fällt verletzt aus.",
                index, rules, "svw")
    assert a.decision != "relevant"
