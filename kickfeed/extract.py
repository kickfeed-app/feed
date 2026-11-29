"""Auswertung einer Meldung: Welche Spieler, welcher Verein, welcher Status?

Das Ergebnis sind "Findings" (Befunde). Ob daraus eine neue Story, ein Update
oder ein Duplikat wird, entscheidet stories.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Rules, StatusRule
from .players import Index
from .text import words_before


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


@dataclass
class Analysis:
    findings: list[Finding]
    clubs: list[str]
    ambiguous_names: list[str]
    decision: str               # "relevant" | "irrelevant" | "unklar"
    reason: str


POSITIVE_LADDER = {"reha", "lauftraining", "mannschaftstraining", "kader"}


def _all_status_hits(text: str, rules: Rules) -> list[tuple[StatusRule, int, str]]:
    """Alle Status-Treffer in Prioritätsreihenfolge (Reihenfolge in rules.yaml).

    "Fällt aus"-Wörter direkt nach Rückblick-Wörtern ("nach Kreuzbandriss") zählen nicht.
    """
    hits = []
    for status in rules.statuses:
        for rx in status.patterns:
            for m in rx.finditer(text):
                # Rückblick nur bei Hauptwörtern ("nach Kreuzbandriss"), nicht bei Verben ("muss nach ... operiert werden")
                if status.key == "ausfall" and m.group(0)[:1].isupper():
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
            if status.key == "ausfall" and not _is_negated(text, pos, rules):
                conflict = True
    return best[0], best[1], best[2], conflict


def _is_negated(text: str, pos: int, rules: Rules) -> bool:
    before = words_before(text, pos, rules.negation_window + 1)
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
        return Analysis([f], clubs, [], "relevant", "; ".join(reasons))

    players, ambiguous = index.resolve_players(text, set(clubs))
    if not players:
        why = "mehrdeutiger Name: " + ", ".join(ambiguous) if ambiguous else "kein Spieler erkannt"
        return Analysis([], clubs, ambiguous, "unklar", f"{reasons[0]}, aber {why}")

    findings = [
        Finding(status.key, status.category, p.id, p.club_id, negated, speculative, matched, list(reasons))
        for p in players
    ]
    return Analysis(findings, clubs, ambiguous, "relevant", "; ".join(reasons))
