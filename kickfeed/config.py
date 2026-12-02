"""Lädt die YAML-Dateien aus config/ (Vereine, Quellen, Regeln, Korrekturen)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("KICKFEED_CONFIG", ROOT / "config"))


def _load(name: str) -> dict:
    path = CONFIG_DIR / name
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass
class Club:
    id: str
    name: str
    aliases: list[str]
    color: str
    openligadb: str = ""
    wikipedia_en: str = ""
    bluesky: str = ""
    motto: str = ""          # Text, der im Hintergrund der Karten wiederholt wird
    motto_symbol: str = ""   # Zeichen zwischen den Motto-Schriftzügen (z. B. "$")
    motto_symbol_color: str = "#FFD400"
    motto_color: str = ""        # Schriftfarbe des Mottos auf hellem Grund (sonst Vereinsfarbe)
    motto_color_dark: str = ""   # Schriftfarbe im Dunkelmodus (sonst wie oben)


@dataclass
class Source:
    id: str
    name: str
    type: str
    status: str
    raw: dict = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        # KICKFEED_KOMMERZIELL=1: Quellen mit "kommerziell: nein" werden abgeschaltet (Schalter für einen Start mit Geld)
        if os.environ.get("KICKFEED_KOMMERZIELL") == "1" and not self.commercial_ok:
            return False
        return self.status == "erlaubt"

    @property
    def low_trust(self) -> bool:
        """vertrauen: niedrig (Fanseiten) -> Meldung erscheint erst, wenn eine zweite Quelle sie bestätigt."""
        return str(self.raw.get("vertrauen", "hoch")).lower() == "niedrig"

    @property
    def commercial_ok(self) -> bool:
        """kommerziell: nein -> vor einem kommerziellen Start abschalten (z. B. Spiegel-Bots, Fanseiten)."""
        return str(self.raw.get("kommerziell", "ja")).lower() not in ("nein", "false", "no")


@dataclass
class StatusRule:
    key: str
    label: str
    category: str
    symbol_default: str
    patterns: list[re.Pattern]
    club_level: bool = False
    ignore: list[re.Pattern] = field(default_factory=list)   # Kontext, in dem der Status NICHT zählt
    duplicate_if_story_in: list[str] = field(default_factory=list)  # bringt nichts Neues, wenn Story schon so steht


@dataclass
class Rules:
    ladder: list[str]
    ladder_closed_at: str
    statuses: list[StatusRule]          # in Prioritätsreihenfolge
    negation_words: list[str]
    negation_window: int
    speculation_patterns: list[re.Pattern]
    question_mark_is_speculation: bool
    thresholds: dict
    lookback_words: list[str] = field(default_factory=list)
    lookback_window: int = 2
    details: dict = field(default_factory=dict)          # Rohdaten für details.py
    lineup: dict = field(default_factory=dict)           # Rohdaten für lineup.py (Startelf)
    ki: dict = field(default_factory=dict)               # KI-Auswertung (llm.py)

    def status(self, key: str) -> StatusRule | None:
        for s in self.statuses:
            if s.key == key:
                return s
        return None

    def level(self, key: str | None) -> int | None:
        if key in self.ladder:
            return self.ladder.index(key)
        return None


def _compile(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.IGNORECASE)


def load_clubs() -> list[Club]:
    data = _load("clubs.yaml")
    return [
        Club(
            id=c["id"],
            name=c["name"],
            aliases=list(c.get("aliases", [])),
            color=c.get("color", "#888888"),
            openligadb=c.get("openligadb", ""),
            wikipedia_en=c.get("wikipedia_en", ""),
            bluesky=c.get("bluesky", ""),
            motto=c.get("motto", ""),
            motto_symbol=c.get("motto_symbol", ""),
            motto_symbol_color=c.get("motto_symbol_color", "#FFD400"),
            motto_color=c.get("motto_color", ""),
            motto_color_dark=c.get("motto_color_dark", ""),
        )
        for c in data.get("clubs", [])
    ]


def load_sources() -> list[Source]:
    data = _load("sources.yaml")
    return [
        Source(id=s["id"], name=s["name"], type=s["type"], status=s.get("status", "gesperrt"), raw=s)
        for s in data.get("sources", [])
    ]


def load_rules() -> Rules:
    data = _load("rules.yaml")
    statuses = []
    for key, s in (data.get("statuses") or {}).items():
        statuses.append(
            StatusRule(
                key=key,
                label=s.get("label", key),
                category=s.get("category", "sonstiges"),
                symbol_default=s.get("symbol_default", "?"),
                patterns=[_compile(p) for p in s.get("patterns", [])],
                club_level=bool(s.get("club_level", False)),
                ignore=[_compile(p) for p in s.get("ignore_if", [])],
                duplicate_if_story_in=list(s.get("duplicate_if_story_in", [])),
            )
        )
    neg = data.get("negations") or {}
    spec = data.get("speculation") or {}
    look = data.get("lookback") or {}
    return Rules(
        ladder=list(data.get("ladder", [])),
        ladder_closed_at=data.get("ladder_closed_at", "kader"),
        statuses=statuses,
        negation_words=[w.lower() for w in neg.get("words", [])],
        negation_window=int(neg.get("window_words", 4)),
        speculation_patterns=[_compile(p) for p in spec.get("words", [])],
        question_mark_is_speculation=bool(spec.get("question_mark_headline", True)),
        thresholds=dict(data.get("thresholds") or {}),
        lookback_words=[w.lower() for w in look.get("words", [])],
        lookback_window=int(look.get("window_words", 2)),
        details=dict(data.get("details") or {}),
        ki=dict(data.get("ki") or {}),
        lineup=dict(data.get("lineup") or {}),
    )


def load_corrections() -> list[dict]:
    return list(_load("korrekturen.yaml").get("korrekturen") or [])


def load_manual_players() -> list[dict]:
    return list(_load("players_manual.yaml").get("players") or [])
