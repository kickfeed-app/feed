"""Erkennung von Status, Verneinungen, Vermutungen und Spielern."""

from kickfeed.extract import analyze


def one(title, index, rules, hint=None):
    a = analyze(title, "", index, rules, hint)
    assert a.decision == "relevant", a.reason
    assert len(a.findings) == 1, a.findings
    return a.findings[0]


def test_injury(index, rules):
    f = one("FC Bayern: Tom Keller muss operiert werden", index, rules)
    assert f.status == "ausfall" and f.player_id == "fcb-tom-keller" and not f.negated and not f.speculative


def test_training_progress(index, rules):
    assert one("Werder: Lukas Brandt zurück im Mannschaftstraining", index, rules).status == "mannschaftstraining"
    assert one("Lukas Brandt erstmals wieder im Lauftraining", index, rules).status == "lauftraining"


def test_negation_flips(index, rules):
    f = one("BVB: Jonas Weber weiterhin nicht im Mannschaftstraining", index, rules)
    assert f.status == "mannschaftstraining" and f.negated


def test_speculation_word(index, rules):
    f = one("Bayern: Tom Keller könnte ausfallen", index, rules)
    assert f.speculative


def test_question_headline_is_speculation(index, rules):
    assert one("Fällt Tom Keller aus?", index, rules).speculative


def test_lookback_injury_word_ignored(index, rules):
    # "nach Kreuzbandriss" beschreibt die Vergangenheit -> Fortschritt zählt, kein Widerspruch
    f = one("Nach Kreuzbandriss: Lukas Brandt zurück im Mannschaftstraining", index, rules)
    assert f.status == "mannschaftstraining" and not f.speculative


def test_conflict_gives_question_mark(index, rules):
    f = one("Comeback verschoben: Lukas Brandt fällt weiter aus", index, rules)
    assert f.speculative       # Fortschritt und Ausfall gleichzeitig -> im Zweifel "?"


def test_ban_beats_injury_words(index, rules):
    assert one("Gelbsperre: Bayern muss auf Tom Keller verzichten", index, rules).status == "sperre"


def test_irrelevant(index, rules):
    a = analyze("Stadionumbau: Schalke plant neue Tribüne", "", index, rules)
    assert a.decision == "irrelevant"


def test_ambiguous_surname_not_guessed(index, rules):
    a = analyze("Schulz fällt aus", "", index, rules)
    assert a.decision == "unklar" and "schulz" in a.reason


def test_ambiguous_surname_resolved_by_club(index, rules):
    f = one("Schalke: Schulz fällt aus", index, rules)
    assert f.player_id == "s04-tim-schulz"


def test_common_word_surname_needs_full_name(index, rules):
    # "Neuer" ist auch ein normales Wort -> "Neuer Trainer" darf nicht Manuel Neuer treffen
    a = analyze("Neuer Trainer in Mainz: Mainz 05 trennt sich von Trainer", "", index, rules)
    assert all(f.player_id is None for f in a.findings)
    assert one("Manuel Neuer fällt aus", index, rules).player_id == "fcb-manuel-neuer"


def test_particle_surname(index, rules):
    assert one("Bayern bangt: de Ligt verletzt", index, rules).player_id == "fcb-matthijs-de-ligt"


def test_lowercase_surname_not_matched(index, rules):
    a = analyze("keller-Party nach dem Sieg, Spieler verletzt", "", index, rules)
    assert a.decision != "relevant"


def test_coach_change_is_club_level(index, rules):
    a = analyze("Mainz 05 trennt sich von Trainer", "", index, rules)
    assert a.decision == "relevant"
    f = a.findings[0]
    assert f.player_id is None and f.club_id == "m05" and f.category == "trainer"


def test_bluesky_club_hint(index, rules):
    f = one("Gute Nachrichten: Brandt ist zurück im Kader!", index, rules, hint="svw")
    assert f.status == "kader" and f.player_id == "svw-lukas-brandt"


def test_genitive_s(index, rules):
    assert one("Kellers Rückkehr in den Kader", index, rules).player_id == "fcb-tom-keller"


# ---------------------------------------------------------------------------
# Mehrere Spieler in einer Meldung: Status je Satz (echte Fälle aus dem ersten Lauf)
# ---------------------------------------------------------------------------
def _status_by_player(a):
    return {f.player_id: (f.status, f.negated, f.speculative) for f in a.findings}


def test_each_player_gets_status_of_own_sentence(index, rules):
    a = analyze("Personal-Update", "Lukas Brandt kehrt zurück. Der Einsatz von Tom Keller ist fraglich.",
                index, rules, "svw")
    got = _status_by_player(a)
    assert got["svw-lukas-brandt"][0] == "kader"
    assert got["fcb-tom-keller"][0] == "fraglich"


def test_upcoming_return_is_speculative(index, rules):
    a = analyze("Personal-Update", "Lukas Brandt steht vor einer Rückkehr in den Spieltagskader.", index, rules, "svw")
    f = a.findings[0]
    assert f.status == "kader" and f.speculative


def test_player_without_status_in_own_sentence_is_not_guessed(index, rules):
    a = analyze("Nach dem 3:3", "Tom Keller galt als Matchwinner. Lukas Brandt spricht über sein Comeback.",
                index, rules, "svw")
    got = _status_by_player(a)
    assert "fcb-tom-keller" not in got
    assert got["svw-lukas-brandt"][0] == "kader"


def test_sentence_split_keeps_club_names_with_dots(index, rules):
    a = analyze("Köln", "Tom Keller und Lukas Brandt fallen gegen den 1. FC Köln aus.", index, rules)
    assert a.decision == "relevant"
    got = _status_by_player(a)
    assert got["fcb-tom-keller"][0] == "ausfall" and got["svw-lukas-brandt"][0] == "ausfall"


def test_surname_that_is_a_first_name_needs_full_name(clubs):
    from kickfeed.players import Index, make_player
    idx = Index(clubs, [make_player("Lennart Karl", "fcb")])
    assert idx.resolve_players("Karl-Heinz Rummenigge fällt mit einem Infekt aus", {"fcb"})[0] == []
    assert [p.id for p in idx.resolve_players("Lennart Karl fällt mit einem Infekt aus", {"fcb"})[0]] == ["fcb-lennart-karl"]


def test_update_on_known_injury_is_not_a_new_absence(index, rules):
    # Korrektur #3: "Neuer gibt Update zu seiner Verletzung" ist keine neue Ausfallmeldung
    a = analyze("Bayern-Torhüter Tom Keller gibt Update zu seiner Verletzung", "", index, rules)
    assert a.decision != "relevant" or a.findings[0].status != "ausfall"
    a = analyze("Tom Keller fällt wegen seiner Verletzung weiter aus", "", index, rules)
    assert a.findings and a.findings[0].status == "ausfall"


# Korrektur #5 (Karetsas) und #4 (Manuel Baum statt Elias Baum)
def test_injured_substitution_is_not_yet_absence(index, rules):
    a = analyze("BVB-Schock: Tom Keller muss verletzt ausgewechselt werden", "", index, rules)
    assert a.findings[0].status == "verletzt_ausgewechselt" and a.findings[0].label == "" 
    a = analyze("Tom Keller wurde verletzt ausgewechselt und fällt wochenlang aus", "", index, rules)
    assert a.findings[0].status == "ausfall"


def test_other_first_name_or_role_before_surname(clubs):
    from kickfeed.players import Index, make_player
    idx = Index(clubs, [make_player("Elias Baum", "sge")])
    assert idx.resolve_players("Rote Karte für Manuel Baum: Augsburgs Coach gesperrt", {"sge"})[0] == []
    assert idx.resolve_players("Trainer Baum sah Rot", {"sge"})[0] == []
    assert [p.id for p in idx.resolve_players("Eintracht: Baum sah Rot", {"sge"})[0]] == ["sge-elias-baum"]
    assert [p.id for p in idx.resolve_players("Elias Baum sah Rot", {"sge"})[0]] == ["sge-elias-baum"]


def test_substitution_with_minute_and_knock(index, rules):
    a = analyze("Nächster Schock um BVB-Profi Tom Keller",
                "Tom Keller musste in der 39. Minute ausgewechselt werden, nachdem er einen Schlag aufs Knie bekam.",
                index, rules)
    assert a.findings[0].status == "verletzt_ausgewechselt"


def test_tactical_substitution_is_not_injury(index, rules):
    a = analyze("Tom Keller wurde in der 70. Minute ausgewechselt", "Der Trainer wollte frische Kräfte bringen.", index, rules)
    assert a.decision != "relevant"



def test_comeback_after_long_ban_is_not_a_new_ban(index, rules):
    # Vušković (HSV), 11/2026: "Comeback nach vier Jahren Sperre" ist keine neue Sperre
    a = analyze("Als wäre er nie weg gewesen",
                "Tom Keller feierte beim 0:0 sein Pflichtspiel-Comeback nach vier Jahren Sperre.",
                index, rules, None)
    assert all(f.status != "sperre" for f in a.findings), a.findings


def test_substitution_is_not_a_transfer(index, rules):
    # X-Spiegel der Vereine (Live-Ticker), 12/2026
    for title in ("Wir wechseln: Tom Keller kommt für Lukas Brandt.", "Wechsel in der Zentrale: Tom Keller für Lukas Brandt 🔄"):
        a = analyze(title, "", index, rules, None)
        assert all(f.status != "transfer" for f in a.findings), (title, a.findings)


def test_match_comeback_is_not_a_return(index, rules):
    a = analyze("Tom Keller rescues point in stunning Bayern comeback versus Dortmund", "", index, rules, None)
    assert all(f.status != "kader" for f in a.findings), a.findings


def test_other_first_name_international(index, rules):
    # "Archie Brown" ist nicht der Spieler mit Nachnamen Brown
    names = [m.alias for m in index.find_players("Archie Keller has a release clause worth around €23m")]
    assert "Keller" not in names


def test_status_word_belonging_to_other_player(index, rules):
    # "Urbig auch nach der Rückkehr von Neuer im Tor lassen" -> Rückkehr gehört Neuer, nicht Urbig (12/2026)
    a = analyze("Experte: Tom Keller auch nach der Rückkehr von Lukas Brandt im Tor lassen", "", index, rules, None)
    by = {f.player_id: f.status for f in a.findings}
    keller = [p.id for p in index.players.values() if p.name == "Tom Keller"][0]
    assert keller not in by


def test_future_return_is_not_a_return(index, rules):
    for title in ("Er würde auf die Bank gehen, once Tom Keller returns",
                  "Tresoldi: Perspektive nach Tom Kellers Rückkehr entscheidend",
                  "Experte bringt Rückkehr von Robert Lewandowski als Ersatz für Tom Keller ins Spiel",
                  "Tom Keller provides update on comeback from injury"):
        a = analyze(title, "Mehr dazu im Artikel.", index, rules, None)
        assert all(f.status != "kader" for f in a.findings), (title, a.findings)
