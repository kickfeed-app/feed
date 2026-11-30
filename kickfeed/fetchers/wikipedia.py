"""Spielerliste aus dem Abschnitt "Current squad" der englischen Wikipedia-Artikel.

Namen sind Fakten. Spieler aus "Out on loan" werden übersprungen (die spielen woanders).
Manuelle Ergänzungen stehen in config/players_manual.yaml und haben Vorrang.
"""

from __future__ import annotations

import re

from . import http

API = "https://en.wikipedia.org/w/api.php"

_HEADING = re.compile(r"^(=+)\s*(.*?)\s*\1\s*$", re.M)
_TEMPLATE = re.compile(r"\{\{\s*(?:fs player|football squad player)\s*\|(.*?)\}\}", re.I | re.S)
_LINK = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]")
FIRST_TEAM_SECTIONS = ("current squad", "first-team squad", "first team squad", "under contract")
SKIP_SECTIONS = ("loan", "reserve", "youth", "ii", "under-", "u23", "u19", "women", "former", "retired")


def _split_params(body: str) -> list[str]:
    """Trennt Vorlagen-Parameter an '|', aber nicht innerhalb von [[...]] oder {{...}}."""
    parts, depth, cur, i = [], 0, [], 0
    while i < len(body):
        two = body[i:i + 2]
        if two in ("[[", "{{"):
            depth += 1
            cur.append(two)
            i += 2
            continue
        if two in ("]]", "}}"):
            depth = max(0, depth - 1)
            cur.append(two)
            i += 2
            continue
        ch = body[i]
        if ch == "|" and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _clean_name(raw: str) -> str:
    m = _LINK.search(raw)
    name = m.group(1) if m else raw
    name = re.sub(r"\{\{.*?\}\}|<.*?>|\(.*?\)", "", name)
    return " ".join(name.replace("'", "").split())


def parse_squad(wikitext: str) -> list[str]:
    """Namen aller Spieler im aktuellen Kader."""
    headings = list(_HEADING.finditer(wikitext))
    # Abschnitte mit Spieler-Vorlagen sammeln, "Out on loan" usw. auslassen.
    sections: list[tuple[str, str]] = []
    if not headings:
        sections.append(("", wikitext))
    for i, h in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(wikitext)
        sections.append((h.group(2).lower(), wikitext[h.end():end]))

    # "Other players under contract": gehören zur ersten Mannschaft, oft ohne Rückennummer
    # (z. B. nach einer Sperre oder Verletzung) – fehlten bisher (Vušković, HSV, 11/2026).
    preferred = [
        body for title, body in sections
        if any(k in title for k in FIRST_TEAM_SECTIONS) and "loan" not in title
    ]
    bodies = preferred or [
        body for title, body in sections
        if ("squad" in title or "players" in title) and not any(s in title for s in SKIP_SECTIONS)
    ]
    names: list[str] = []
    for body in bodies:
        for tm in _TEMPLATE.finditer(body):
            params = {}
            for part in _split_params(tm.group(1)):
                if "=" in part:
                    k, v = part.split("=", 1)
                    params[k.strip().lower()] = v.strip()
            raw = params.get("name", "")
            if not raw:
                continue
            name = _clean_name(raw)
            if name and name not in names:
                names.append(name)
    return names


def _wikitext_with_links(title: str) -> str:
    resp = http.get(
        API,
        params={"action": "parse", "page": title, "prop": "wikitext", "format": "json",
                "formatversion": "2", "redirects": "1"},
        check_robots=False,
    )
    return (resp.json().get("parse") or {}).get("wikitext", "")


def fetch_squad(article: str) -> list[str]:
    text = _wikitext_with_links(article)
    names = parse_squad(text)
    if names:
        return names
    # Manche Vereine haben den Kader in einer eigenen Unterseite/Vorlage.
    m = re.search(r"\{\{\s*([^{}|]*squad[^{}|]*)\s*\}\}", text, re.I)
    if m:
        return parse_squad(_wikitext_with_links("Template:" + m.group(1).strip()))
    return []
