"""Startelf erkennen: Vereins-Post mit Aufstellung -> Verein + Liste der Startspieler.

Die Namen stehen meist in der Bildbeschreibung der Aufstellungsgrafik. Ersatzspieler
(alles nach "Bank", "Ersatz" ...) zählen nicht. Erkannt wird nur, wenn genug Spieler
eines Vereins gefunden werden; sonst wird nicht geraten.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Rules
from .fetchers.bluesky import ALT_MARK
from .players import Index


@dataclass
class Lineup:
    club_id: str
    player_ids: list[str]


def _rx(p: str) -> re.Pattern:
    return re.compile(p, re.IGNORECASE)


def _cut_bench(text: str, markers: list[re.Pattern]) -> str:
    cut = len(text)
    for rx in markers:
        m = rx.search(text)
        if m:
            cut = min(cut, m.start())
    return text[:cut]


def is_lineup_text(title: str, body: str, rules: Rules) -> bool:
    return any(_rx(p).search(f"{title}\n{body}") for p in (rules.lineup or {}).get("patterns", []))


def other_competition(title: str, body: str, rules: Rules) -> bool:
    """Aufstellung/Kader für Pokal, Europapokal, Testspiel ... (keine Kickbase-Punkte)."""
    text = f"{title}\n{body.split(ALT_MARK)[0]}"
    return any(_rx(p).search(text) for p in (rules.lineup or {}).get("other_competitions", []))


def detect(title: str, body: str, index: Index, rules: Rules, club_hint: str | None) -> Lineup | None:
    cfg = rules.lineup or {}
    text = f"{title}\n{body}"
    if not club_hint or not any(_rx(p).search(text) for p in cfg.get("patterns", [])):
        return None
    markers = [_rx(p) for p in cfg.get("bench_markers", [])]
    if ALT_MARK in body:
        parts = body.split(ALT_MARK)[1:]                 # nur die Bildbeschreibungen
        names_text = "\n".join(_cut_bench(p, markers) for p in parts)
    else:
        names_text = _cut_bench(text, markers)
    players, _amb = index.resolve_players(names_text, {club_hint})
    ids = [p.id for p in players if p.club_id == club_hint]
    if len(ids) < int(cfg.get("min_players", 7)):
        return None
    return Lineup(club_hint, ids)
