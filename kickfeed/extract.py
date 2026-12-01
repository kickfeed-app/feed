"""Auswertung einer Meldung: Welche Spieler, welcher Verein, welcher Status?

Das Ergebnis sind "Findings" (Befunde). Ob daraus eine neue Story, ein Update
oder ein Duplikat wird, entscheidet stories.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import details as details_mod
from .config import Rules, StatusRule
from .players import Index
from .text import fold, words_before


@dataclass
class Finding:
    status: str                 # Schlüssel aus rules.yaml, z. B. "mannschaftstraining"
    category: str
    player_id: str | None
    club_id: str | None
    negated: bool = False
    speculative: bool = False
    matched: str = ""           # das Wort, das den Status ausgelöst hat (nur intern)
    reasons: list[str] = field(default_factory=list)
    label: str = ""             # spezifischeres Label ("Transfergerücht"), leer = Standard
    detail: str = ""            # Detailzeile ("Muskelfaserriss · 3 Wochen")


@dataclass
class Analysis:
    findings: list[Finding]
    clubs: list[str]
    ambiguous_names: list[str]
    decision: str               # "relevant" | "irrelevant" | "unklar"
    reason: str


# Verletzungs-Status: Rückblick ("nach Kreuzbandriss") und Widerspruch zu Fortschritt gelten für alle
INJURY_STATUSES = {"ausfall", "verletzt", "verletzt_ausgewechselt"}
# "Comeback nach vier Jahren Sperre" ist Rückblick, keine neue Sperre (Vušković, 11/2026)
LOOKBACK_STATUSES = INJURY_STATUSES | {"sperre"}
POSITIVE_LADDER = {"reha", "lauftraining", "mannschaftstraining", "kader"}


def _all_status_hits(text: str, rules: Rules) -> list[tuple[StatusRule, int, str]]:
    """Alle Status-Treffer in Prioritätsreihenfolge (Reihenfolge in rules.yaml).

    "Fällt aus"-Wörter direkt nach Rückblick-Wörtern ("nach Kreuzbandriss") zählen nicht.
    """
    hits = []
    for status in rules.statuses:
        if any(rx.search(text) for rx in status.ignore):     # z. B. Interview über alten Wechsel
            continue
        for rx in status.patterns:
            for m in rx.finditer(text):
                # Rückblick nur bei Hauptwörtern ("nach Kreuzbandriss"), nicht bei Verben ("muss nach ... operiert werden")
                if status.key in LOOKBACK_STATUSES and m.group(0)[:1].isupper():
                    before = words_before(text, m.start(), rules.lookback_window)
                    if any(w in rules.lookback_words for w in before):
                        continue
                hits.append((status, m.start(), m.group(0)))
                break
            else:
                continue
            break
    return hits


def _find_status(text: str, rules: Rules) -> tuple[StatusRule, int, str, bool] | None:
    """Bester Treffer nach Priorität. Viertes Feld: widersprüchliche Signale?"""
    hits = _all_status_hits(text, rules)
    if not hits:
        return None
    best = hits[0]
    conflict = False
    if best[0].key in POSITIVE_LADDER:
        for status, pos, _m in hits[1:]:
            if status.key in INJURY_STATUSES and not _is_negated(text, pos, rules):
                conflict = True
    return best[0], best[1], best[2], conflict


_CLAUSE_END = re.compile(r"[.:!?;\n–]")


def _is_negated(text: str, pos: int, rules: Rules) -> bool:
    # Nur im selben Satzteil: "Nach drei Spielen ohne Sieg: X fällt aus" ist keine Verneinung.
    cut = max((m.end() for m in _CLAUSE_END.finditer(text, 0, pos)), default=0)
    before = words_before(text[cut:pos], pos - cut, rules.negation_window + 1)
    joined = " ".join(before)
    for w in rules.negation_words:
        if " " in w:
            if w in joined:
                return True
        elif w in before:
            return True
    return False


def _is_speculative(title: str, text: str, rules: Rules) -> tuple[bool, str]:
    if rules.question_mark_is_speculation and title.strip().endswith("?"):
        return True, "Überschrift ist eine Frage"
    for rx in rules.speculation_patterns:
        m = rx.search(text)
        if m:
            return True, f"Vermutung: '{m.group(0)}'"
    return False, ""


def analyze(title: str, body: str, index: Index, rules: Rules, club_hint: str | None = None) -> Analysis:
    text = f"{title}\n{body}".strip()

    club_ids = [m.ref for m in index.find_clubs(text)]
    if club_hint:
        club_ids.insert(0, club_hint)
    clubs = list(dict.fromkeys(club_ids))      # Reihenfolge behalten, doppelte raus

    hit = _find_status(text, rules)
    if not hit:
        return Analysis([], clubs, [], "irrelevant", "kein Fantasy-relevanter Status erkannt")
    status, pos, matched, conflict = hit

    negated = _is_negated(text, pos, rules)
    speculative, spec_reason = _is_speculative(title, text, rules)
    if conflict and not speculative:
        speculative, spec_reason = True, "widersprüchliche Signale (Fortschritt und Ausfall)"

    reasons = [f"Status '{status.key}' durch '{matched}'"]
    if negated:
        reasons.append("verneint")
    if speculative:
        reasons.append(spec_reason)

    if status.club_level:
        if not clubs:
            return Analysis([], clubs, [], "unklar", f"{reasons[0]}, aber kein Verein erkannt")
        f = Finding(status.key, status.category, None, clubs[0], negated, speculative, matched, reasons)
        _add_details(f, text, index, rules)
        return Analysis([f], clubs, [], "relevant", "; ".join(reasons))

    players, ambiguous = index.resolve_players(text, set(clubs))
    if not players:
        why = "mehrdeutiger Name: " + ", ".join(ambiguous) if ambiguous else "kein Spieler erkannt"
        return Analysis([], clubs, ambiguous, "unklar", f"{reasons[0]}, aber {why}")

    if len(players) == 1:
        p = players[0]
        if body.strip():
            # Mit Kurzbeschreibung: Überschrift + nur die Sätze, in denen der Spieler vorkommt
            focus = f"{title}\n{_player_sentences(body, p, index)}".strip()
            title_question = rules.question_mark_is_speculation and title.strip().endswith("?")
            f = _finding_for(focus, p, rules, title_question)
            if f and _status_of_other(focus, f.matched, p, index):
                f = None
            if not f:
                return Analysis([], clubs, ambiguous, "unklar",
                                f"{reasons[0]}, aber nicht im Zusammenhang mit {p.name}")
            _add_details(f, focus, index, rules)
            return Analysis([f], clubs, ambiguous, "relevant", "; ".join(f.reasons))
        f = Finding(status.key, status.category, p.id, p.club_id, negated, speculative, matched, list(reasons))
        _add_details(f, text, index, rules)
        return Analysis([f], clubs, ambiguous, "relevant", "; ".join(reasons))

    # Mehrere Spieler: Jeder bekommt den Status aus SEINEM Satz ("Weiser kehrt zurück,
    # Njinmah ist fraglich"). Steht in seinem Satz kein Status, wird nicht geraten.
    findings, skipped = [], []
    title_question = rules.question_mark_is_speculation and title.strip().endswith("?")
    for p in players:
        part = _player_sentences(text, p, index)
        f = _finding_for(part, p, rules, title_question)
        if f and _status_of_other(part, f.matched, p, index):
            f = None                        # "Urbig ... nach der Rückkehr von Neuer": Rückkehr gehört Neuer
        if f:
            _add_details(f, part, index, rules)
            findings.append(f)
        else:
            skipped.append(p.name)
    if not findings:
        return Analysis([], clubs, ambiguous, "unklar",
                        f"{reasons[0]}, aber keinem der Spieler zuordenbar ({', '.join(skipped)})")
    why = "Status je Satz zugeordnet" + (f"; ohne Status: {', '.join(skipped)}" if skipped else "")
    return Analysis(findings, clubs, ambiguous, "relevant", why)


def _status_of_other(part: str, matched: str, player, index: Index) -> bool:
    """Das Status-Wort gehört ausdrücklich einem ANDEREN Spieler im Satz:
    "Rückkehr von Manuel Neuer", "Comeback des Kapitäns Neuer", "Neuer's comeback", "absence of Harry Kane"."""
    if not matched:
        return False
    w = re.escape(matched)
    # "Rückkehr von Robert Lewandowski" (kein Bundesliga-Spieler, aber eindeutig jemand anderes)
    own = {fold(a) for a in player.aliases} | {fold(t) for a in player.aliases for t in a.split()}
    for m in re.finditer(rf"{w}\s+(?:von|des|of)\s+((?:[A-ZÄÖÜ][\w'’-]+\s*){{1,3}})", part, re.IGNORECASE):
        names = [t for t in m.group(1).split() if t[:1].isupper()]
        if names and not any(fold(t) in own for t in names):
            return True
    others = [m for m in index.find_players(part) if m.ref != player.id]
    if not others:
        return False
    for m in others:
        name = re.escape(m.alias)
        if re.search(rf"{w}\s+(?:von|des|der|of)\s+(?:\S+\s+){{0,2}}{name}", part, re.IGNORECASE):
            return True
        if re.search(rf"{name}(?:'s|’s|s)?\s+(?:\S+\s+){{0,1}}{w}", part, re.IGNORECASE) and \
                re.search(rf"{name}(?:'s|’s)", part):
            return True
    return False


# Satzgrenzen: nach . ! ? (nicht nach Ziffern wie "1. FC Köln") und an Zeilenumbrüchen.
_SENTENCE_SPLIT = re.compile(r"(?<=[^\d\s][.!?])\s+|\n+")


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for m in _SENTENCE_SPLIT.finditer(text):
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return [(a, b) for a, b in spans if b > a]


def _player_sentences(text: str, player, index: Index) -> str:
    """Alle Sätze, in denen der Spieler vorkommt (zusammengefügt)."""
    keys = {fold(a) for a in player.aliases}
    positions = [m.start for m in index.find_players(text) if fold(m.alias) in keys or m.ref == player.id]
    spans = _sentence_spans(text)
    picked = [text[a:b] for a, b in spans if any(a <= pos < b for pos in positions)]
    return " ".join(dict.fromkeys(picked))


def _finding_for(part: str, player, rules: Rules, title_question: bool) -> Finding | None:
    hit = _find_status(part, rules)
    if not hit:
        return None
    status, pos, matched, conflict = hit
    if status.club_level:
        return None
    negated = _is_negated(part, pos, rules)
    speculative, spec_reason = (True, "Überschrift ist eine Frage") if title_question else _is_speculative("", part, rules)
    if conflict and not speculative:
        speculative, spec_reason = True, "widersprüchliche Signale (Fortschritt und Ausfall)"
    reasons = [f"Status '{status.key}' durch '{matched}' (im Satz des Spielers)"]
    if negated:
        reasons.append("verneint")
    if speculative:
        reasons.append(spec_reason)
    return Finding(status.key, status.category, player.id, player.club_id, negated, speculative, matched, reasons)


def _add_details(f: Finding, text: str, index: Index, rules: Rules) -> None:
    """Spezifischeres Label und Detailzeile (nicht bei verneinten Meldungen)."""
    if f.negated:
        return
    dest = details_mod.transfer_destination(text, index, f.club_id) if f.category == "transfer" else ""
    d = details_mod.extract(f.status, f.category, text, f.speculative, rules, destination=dest)
    f.label, f.detail = d.label, d.detail

