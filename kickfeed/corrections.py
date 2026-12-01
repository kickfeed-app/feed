"""Manuelle Korrekturen aus config/korrekturen.yaml.

Sie überschreiben bei jedem Lauf die automatische Entscheidung und landen
beim ersten Auftauchen einmalig im Fehlerprotokoll (Testfall fürs Lernen).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from .timeutil import iso

VALID_FIELDS = {"symbol", "status", "spieler", "nicht_relevant", "duplikat", "loeschen", "anzeige", "detail"}
VALID_SYMBOLS = {"↑", "↓", "→", "?"}


@dataclass
class Overrides:
    symbol: dict[str, str] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)
    player: dict[str, str] = field(default_factory=dict)
    hidden: set[str] = field(default_factory=set)
    merged_into: dict[str, str] = field(default_factory=dict)
    label: dict[str, str] = field(default_factory=dict)      # eigener Anzeigetext (falsch: anzeige)
    detail: dict[str, str] = field(default_factory=dict)     # eigene Detailzeile (falsch: detail)
    problems: list[str] = field(default_factory=list)


def _hash(entry: dict) -> str:
    return hashlib.sha1(json.dumps(entry, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def load(conn: sqlite3.Connection, entries: list[dict], now: datetime) -> Overrides:
    ov = Overrides()
    for e in entries:
        sid = str(e.get("story", "")).strip()
        fld = str(e.get("falsch", "")).strip()
        val = e.get("richtig")
        val = "" if val is None else str(val).strip()
        if not sid or fld not in VALID_FIELDS:
            ov.problems.append(f"Ungültige Korrektur: {e}")
            continue
        story = conn.execute("SELECT * FROM stories WHERE id = ?", (sid,)).fetchone()
        if not story:
            ov.problems.append(f"Unbekannte Story-ID in Korrektur: {sid}")
            continue

        if fld == "symbol":
            if val not in VALID_SYMBOLS:
                ov.problems.append(f"Ungültiges Symbol '{val}' für {sid}")
                continue
            ov.symbol[sid] = val
            was = story["symbol"]
        elif fld == "status":
            ov.status[sid] = val
            was = story["status"]
        elif fld == "spieler":
            ov.player[sid] = val
            was = story["player_id"]
        elif fld == "anzeige":                 # eigener Text statt automatischem Label
            if not val:
                ov.problems.append(f"Leere Anzeige für {sid}")
                continue
            ov.label[sid] = val
            was = story["label"] or story["status"]
        elif fld == "detail":                  # eigene Detailzeile ("Schwere Oberschenkelverletzung")
            if not val:
                ov.problems.append(f"Leere Detailzeile für {sid}")
                continue
            ov.detail[sid] = val
            was = story["detail"] or "(leer)"
        elif fld == "duplikat":
            ov.hidden.add(sid)
            if val:
                ov.merged_into[sid] = val
            was = "eigene Story"
        else:   # nicht_relevant, loeschen
            ov.hidden.add(sid)
            was = "angezeigt"

        h = _hash(e)
        if not conn.execute("SELECT 1 FROM corrections WHERE hash = ?", (h,)).fetchone():
            conn.execute(
                "INSERT INTO corrections(hash, story_id, field, value, reason, date, first_seen) VALUES(?,?,?,?,?,?,?)",
                (h, sid, fld, val, e.get("grund", ""), str(e.get("datum", "")), iso(now)),
            )
            conn.execute(
                "INSERT INTO errors(kind, story_id, field, was, correct, reason, created_at) VALUES(?,?,?,?,?,?,?)",
                ("manuell", sid, fld, str(was), val, e.get("grund", ""), iso(now)),
            )
    return ov
