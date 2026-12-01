"""Genauere Angaben für eine Karte: Art der Verletzung, Dauer, Grund einer Sperre,
Art eines Transfers, was beim Trainer passiert ist.

Ergebnis: ein spezifischeres Label (z. B. "Transfergerücht", "Trainer entlassen") und
eine kurze Detailzeile (z. B. "Muskelfaserriss · 3 Wochen"). Beides sind eigene,
kurze Faktenangaben, nie Text aus der Quelle. Wird nichts gefunden, bleibt es leer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Rules
from .text import words_before

NUMBER_WORDS = {
    "ein": 1, "eine": 1, "einen": 1, "einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5,
    "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10, "elf": 11, "zwölf": 12,
}
UNITS = {  # Schreibweise im Text -> (Einzahl, Mehrzahl)
    "tag": ("Tag", "Tage"), "tage": ("Tag", "Tage"), "tagen": ("Tag", "Tage"),
    "woche": ("Woche", "Wochen"), "wochen": ("Woche", "Wochen"),
    "monat": ("Monat", "Monate"), "monate": ("Monat", "Monate"), "monaten": ("Monat", "Monate"),
    "spiel": ("Spiel", "Spiele"), "spiele": ("Spiel", "Spiele"), "spielen": ("Spiel", "Spiele"),
    "pflichtspiel": ("Spiel", "Spiele"), "pflichtspiele": ("Spiel", "Spiele"),
}
_NUM = r"(\d{1,2}|" + "|".join(NUMBER_WORDS) + r")"
_DURATION = re.compile(
    rf"\b{_NUM}(?:\s*(?:bis|-|–)\s*{_NUM})?\s+({'|'.join(sorted(UNITS, key=len, reverse=True))})\b",
    re.IGNORECASE,
)


@dataclass
class Details:
    label: str = ""       # spezifischeres Label, leer = Standard-Label des Status
    detail: str = ""      # kurze Detailzeile, leer = keine


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.IGNORECASE)


_CACHE: dict[int, dict] = {}


def _compiled(rules_id: int, rules: Rules) -> dict:
    if rules_id in _CACHE:
        return _CACHE[rules_id]
    d = rules.details

    def table(name):
        return [(label, [_rx(p) for p in pats]) for label, pats in (d.get(name) or {}).items()]

    def plain(name):
        return [_rx(p) for p in d.get(name) or []]

    _CACHE[rules_id] = {
        "injuries": table("injuries"),
        "suspensions": table("suspensions"),
        "durations": table("durations"),
        "skip": {w.lower() for w in d.get("duration_skip_before") or []},
        "severity": {w.lower() for w in d.get("severity") or []},
        "loan": plain("transfer_loan"),
        "sacked": plain("coach_sacked"),
        "new": plain("coach_new"),
    }
    return _CACHE[rules_id]


def _first_match(text: str, table) -> tuple[int, str] | None:
    """Frühester Treffer (Position, Anzeige); bei gleicher Position gewinnt der frühere Tabelleneintrag."""
    best = None
    for label, pats in table:
        for rx in pats:
            m = rx.search(text)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), label)
    return best


def _first_label(text: str, table) -> str:
    best = _first_match(text, table)
    return best[1] if best else ""


_FEMININE_OR_PLURAL = ("verletzung", "probleme", "zerrung", "prellung", "operation", "erschütterung")
_MASCULINE = ("riss", "bruch", "infekt", "meniskus")


def _with_severity(injury: str) -> str:
    """"Oberschenkelverletzung" -> "Schwere Oberschenkelverletzung", "Kreuzbandriss" -> "Schwerer Kreuzbandriss"."""
    low = injury.lower()
    if low.endswith(_FEMININE_OR_PLURAL):
        return f"Schwere {injury}"
    if low.endswith(_MASCULINE):
        return f"Schwerer {injury}"
    return f"{injury} (schwer)"


def _num(token: str) -> int | None:
    token = token.lower()
    if token.isdigit():
        return int(token)
    return NUMBER_WORDS.get(token)


def duration(text: str, rules: Rules) -> str:
    """"3 Wochen", "2–3 Wochen", "1 Spiel", "Saison-Aus" ... oder leer."""
    c = _compiled(id(rules), rules)
    for m in _DURATION.finditer(text):
        before = words_before(text, m.start(), 1)
        if before and before[-1] in c["skip"]:
            continue
        a, b = _num(m.group(1)), _num(m.group(2)) if m.group(2) else None
        if a is None:
            continue
        one, many = UNITS[m.group(3).lower()]
        if b and b > a:
            return f"{a}–{b} {many}"
        return f"{a} {one if a == 1 else many}"
    return _first_label(text, c["durations"])


def extract(status: str, category: str, text: str, speculative: bool, rules: Rules,
            club_names: dict[str, str] | None = None, destination: str = "") -> Details:
    c = _compiled(id(rules), rules)
    parts: list[str] = []
    label = ""

    if category == "verfuegbarkeit" and status in ("ausfall", "fraglich", "reha", "verletzt", "verletzt_ausgewechselt"):
        hit = _first_match(text, c["injuries"])
        injury = hit[1] if hit else ""
        if injury and not (injury == "Operation" and status == "fraglich"):
            if status != "fraglich" and set(words_before(text, hit[0], 2)) & c["severity"]:
                injury = _with_severity(injury)
            parts.append(injury)
        if status == "ausfall":
            dur = duration(text, rules)
            if dur:
                parts.append(dur)

    elif category == "sperre" and status == "sperre":
        reason = _first_label(text, c["suspensions"])
        if reason:
            parts.append(reason)
        dur = duration(text, rules)
        if dur and "Spiel" in dur:
            parts.append(dur)

    elif category == "transfer":
        if speculative:
            label = "Transfergerücht"
        elif any(rx.search(text) for rx in c["loan"]):
            label = "Leihe"
        else:
            label = "Wechsel"
        if destination:
            parts.append(f"zu {destination}")

    elif category == "trainer":
        if any(rx.search(text) for rx in c["sacked"]):
            label = "Trainer entlassen"
        elif any(rx.search(text) for rx in c["new"]):
            label = "Neuer Trainer"

    return Details(label=label, detail=" · ".join(parts))


_DEST_WORDS = {"zu", "zum", "zur", "nach", "joins", "to"}


def transfer_destination(text: str, index, player_club: str | None) -> str:
    """Zielverein, wenn direkt davor "zu/nach" steht ("wechselt zu Werder"). Sonst leer."""
    for m in index.find_clubs(text):
        before = words_before(text, m.start, 2)
        if before and any(w in _DEST_WORDS for w in before):
            club = index.clubs.get(m.ref)
            if club:
                return club.name
    return ""
