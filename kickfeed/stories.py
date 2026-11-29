"""Aus Befunden werden Storys: neu, Update oder Duplikat.

Regeln (aus dem Konzept):
- Duplikat: keine neuen Fakten -> nur Quelle ergänzen, Story rutscht NICHT nach oben.
- Update: mindestens ein Feld ändert sich -> Eintrag im Verlauf, Story rückt nach oben.
- Neue Story: kein offener Stand, oder die alte Story ist abgeschlossen.
- Aufgewärmte alte Meldungen setzen keinen neuen Stand.
- Vermutungen ("könnte") ändern die bestätigte Stufe der Statusleiter nicht.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from .config import Rules
from .extract import POSITIVE_LADDER, Finding
from .text import slug
from .timeutil import iso, parse_iso

NEGATIVE = {"ausfall", "sperre", "fraglich"}


def story_key(f: Finding) -> str:
    if f.player_id:
        return f"spieler:{f.player_id}:{f.category}"
    return f"verein:{f.club_id}:{f.category}"


def compute_symbol(f: Finding, prev_ladder: str | None, rules: Rules) -> str | None:
    """Symbol für einen Befund. None = keine Änderung gegenüber dem bisherigen Stand."""
    if f.speculative:
        return "?"
    if f.negated:
        if f.status in POSITIVE_LADDER or f.status == "sperre_abgesessen":
            return "↓"          # "nicht im Mannschaftstraining" -> kein Fortschritt
        if f.status in NEGATIVE:
            return "↑"          # "keine Verletzung" -> Entwarnung
        return "?"
    rule = rules.status(f.status)
    if f.category == "verfuegbarkeit" and f.status in rules.ladder:
        new_lvl = rules.level(f.status)
        old_lvl = rules.level(prev_ladder)
        if old_lvl is not None:
            if new_lvl > old_lvl:
                return "↑"
            if new_lvl < old_lvl:
                return "↓"
            return None
    return rule.symbol_default if rule else "?"


def _is_closing(f: Finding, rules: Rules) -> bool:
    if f.speculative or f.negated:
        return False
    if f.category == "verfuegbarkeit":
        return f.status == rules.ladder_closed_at
    return f.status == "sperre_abgesessen"


def _new_ladder(f: Finding, old: str | None, rules: Rules) -> str | None:
    if f.category != "verfuegbarkeit" or f.speculative or f.negated:
        return old
    if f.status in rules.ladder:
        return f.status
    return old


def _story_id(conn: sqlite3.Connection, f: Finding, who: str, when: datetime) -> str:
    base = f"{f.club_id or 'x'}-{slug(who)}-{f.category}-{when:%Y%m%d}"
    sid, n = base, 2
    while conn.execute("SELECT 1 FROM stories WHERE id = ?", (sid,)).fetchone():
        sid, n = f"{base}-{n}", n + 1
    return sid


def _add_source(conn, story_id: str, item, now: datetime) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO story_sources(story_id, item_id, source_id, url, added_at) VALUES(?,?,?,?,?)",
        (story_id, item["id"], item["source_id"], item["url"], iso(now)),
    )
    return cur.rowcount > 0


def _log(conn, item, f: Finding | None, decision: str, reason: str, story_id: str | None, now: datetime):
    conn.execute(
        "INSERT INTO decisions(item_id, player_id, decision, reason, story_id, created_at) VALUES(?,?,?,?,?,?)",
        (item["id"], f.player_id if f else None, decision, reason, story_id, iso(now)),
    )


def log_skip(conn, item, decision: str, reason: str, now: datetime) -> None:
    _log(conn, item, None, decision, reason, None, now)


def apply(conn: sqlite3.Connection, item, f: Finding, rules: Rules, who: str, now: datetime) -> str:
    """Wendet einen Befund an. Gibt die Entscheidung zurück."""
    pub = parse_iso(item["published_at"])
    key = story_key(f)
    window = timedelta(hours=float(rules.thresholds.get("duplicate_window_hours", 48)))
    why = "; ".join(f.reasons)

    story = conn.execute(
        "SELECT * FROM stories WHERE story_key = ? AND archived = 0 ORDER BY updated_at DESC LIMIT 1", (key,)
    ).fetchone()
    last_any = conn.execute(
        "SELECT ladder_status FROM stories WHERE story_key = ? ORDER BY updated_at DESC LIMIT 1", (key,)
    ).fetchone()
    prev_ladder = last_any["ladder_status"] if last_any else None

    same_state = bool(story) and (
        story["status"] == f.status
        and bool(story["negated"]) == f.negated
        and bool(story["speculative"]) == f.speculative
    )

    # Abgeschlossene Story: gleiche Info kurz danach = Duplikat, sonst neue Story.
    if story and story["closed"]:
        if same_state and pub - parse_iso(story["last_info_at"]) <= window:
            _add_source(conn, story["id"], item, now)
            _log(conn, item, f, "duplikat", f"gleiche Info wie abgeschlossene Story; {why}", story["id"], now)
            return "duplikat"
        story = None

    if story is None:
        symbol = compute_symbol(f, prev_ladder, rules)
        if symbol is None:                         # gleiche Stufe wie zuletzt bekannt
            symbol = rules.status(f.status).symbol_default if rules.status(f.status) else "?"
        sid = _story_id(conn, f, who, pub)
        ladder = _new_ladder(f, prev_ladder, rules)
        conn.execute(
            """INSERT INTO stories(id, story_key, player_id, club_id, category, status, negated, speculative,
                                   ladder_status, symbol, created_at, updated_at, last_info_at, closed, archived)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
            (sid, key, f.player_id, f.club_id, f.category, f.status, int(f.negated), int(f.speculative),
             ladder, symbol, iso(pub), iso(pub), iso(pub), int(_is_closing(f, rules))),
        )
        conn.execute(
            "INSERT INTO story_events(story_id, at, status, negated, speculative, symbol, item_id) VALUES(?,?,?,?,?,?,?)",
            (sid, iso(pub), f.status, int(f.negated), int(f.speculative), symbol, item["id"]),
        )
        _add_source(conn, sid, item, now)
        _log(conn, item, f, "neu", why, sid, now)
        return "neu"

    # Offene Story vorhanden.
    last_info = parse_iso(story["last_info_at"])
    if same_state:
        _add_source(conn, story["id"], item, now)
        if pub > last_info:
            conn.execute("UPDATE stories SET last_info_at = ? WHERE id = ?", (iso(pub), story["id"]))
        _log(conn, item, f, "duplikat", f"keine neuen Fakten; {why}", story["id"], now)
        return "duplikat"

    if pub < last_info - timedelta(hours=1):
        _log(conn, item, f, "aufgewaermt", f"älter als der aktuelle Stand; {why}", story["id"], now)
        return "aufgewaermt"

    symbol = compute_symbol(f, story["ladder_status"], rules)
    if symbol is None:
        _add_source(conn, story["id"], item, now)
        _log(conn, item, f, "duplikat", f"gleiche Stufe der Statusleiter; {why}", story["id"], now)
        return "duplikat"

    ladder = _new_ladder(f, story["ladder_status"], rules)
    conn.execute(
        """UPDATE stories SET status = ?, negated = ?, speculative = ?, ladder_status = ?, symbol = ?,
                              updated_at = ?, last_info_at = ?, closed = ? WHERE id = ?""",
        (f.status, int(f.negated), int(f.speculative), ladder, symbol, iso(pub), iso(pub),
         int(_is_closing(f, rules)), story["id"]),
    )
    conn.execute(
        "INSERT INTO story_events(story_id, at, status, negated, speculative, symbol, item_id) VALUES(?,?,?,?,?,?,?)",
        (story["id"], iso(pub), f.status, int(f.negated), int(f.speculative), symbol, item["id"]),
    )
    _add_source(conn, story["id"], item, now)
    _log(conn, item, f, "update", why, story["id"], now)
    return "update"


def archive_old(conn: sqlite3.Connection, rules: Rules, now: datetime) -> int:
    days = float(rules.thresholds.get("archive_after_days", 14))
    cutoff = iso(now - timedelta(days=days))
    cur = conn.execute("UPDATE stories SET archived = 1 WHERE archived = 0 AND updated_at < ?", (cutoff,))
    return cur.rowcount
