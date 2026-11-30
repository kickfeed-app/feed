"""Kleine Textwerkzeuge: Normalisieren, Wörter zählen, Ähnlichkeit."""

from __future__ import annotations

import re
import unicodedata

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
_WORD = re.compile(r"[\wÀ-ÿ'-]+", re.UNICODE)


def fold(text: str) -> str:
    """Kleinschreibung, Umlaute ausgeschrieben, Akzente entfernt (für Namensabgleich)."""
    text = text.translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.lower()


def plain_latin(text: str) -> str:
    """Akzente außer deutschen Umlauten entfernen: 'Vušković' -> 'Vuskovic', 'Dinkçi' -> 'Dinkci'.

    Deutsche Medien schreiben ausländische Namen oft ohne Sonderzeichen."""
    out = []
    for ch in text:
        if ch in "äöüÄÖÜß":
            out.append(ch)
            continue
        d = unicodedata.normalize("NFKD", ch)
        out.append("".join(c for c in d if not unicodedata.combining(c)))
    return "".join(out)


def words(text: str) -> list[str]:
    return _WORD.findall(text)


def words_before(text: str, pos: int, n: int) -> list[str]:
    """Die n Wörter direkt vor Position pos (kleingeschrieben)."""
    return [w.lower() for w in words(text[:pos])][-n:]


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")
    return s or "x"
