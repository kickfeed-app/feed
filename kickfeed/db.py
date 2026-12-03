"""SQLite-Datenbank. Speichert vom ersten Tag an alles, was zum Lernen gebraucht wird:
Rohmeldungen, jede Entscheidung mit Begründung, Storys mit Verlauf, Korrekturen, Fehler.

Wichtig: Diese Datei enthält Rohdaten (Überschriften) und gehört NIE ins öffentliche Repo.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS players (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    club_id TEXT NOT NULL,
    aliases TEXT NOT NULL,           -- JSON-Liste
    source TEXT NOT NULL,            -- "wikipedia" | "manuell" | "fixture"
    updated_at TEXT NOT NULL
);

-- Rohmeldungen: nur intern, nie anzeigen.
CREATE TABLE IF NOT EXISTS podcast_episodes (   -- Podcast-Folgen: abgeschrieben, zu alt, Fehler
    source_id TEXT NOT NULL,
    guid TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    status TEXT NOT NULL,            -- fertig | zu_alt | offen | fehler
    tries INTEGER NOT NULL DEFAULT 0,
    segments INTEGER,
    error TEXT,
    updated_at TEXT,
    PRIMARY KEY(source_id, guid)
);

CREATE TABLE IF NOT EXISTS raw_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    external_id TEXT NOT NULL,       -- URL oder Post-ID
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    club_hint TEXT,
    processed INTEGER NOT NULL DEFAULT 0,
    UNIQUE(source_id, external_id)
);

CREATE TABLE IF NOT EXISTS stories (
    id TEXT PRIMARY KEY,
    story_key TEXT NOT NULL,         -- z. B. "spieler:fcb-x:verfuegbarkeit"
    player_id TEXT,
    club_id TEXT,
    category TEXT NOT NULL,
    status TEXT NOT NULL,            -- Status der neuesten Info (Anzeige)
    negated INTEGER NOT NULL DEFAULT 0,
    speculative INTEGER NOT NULL DEFAULT 0,
    ladder_status TEXT,              -- bestätigte Stufe der Statusleiter
    symbol TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,        -- letzte echte Änderung (für Sortierung/Archiv)
    last_info_at TEXT NOT NULL,      -- Zeitpunkt der neuesten Info (für "aufgewärmt")
    closed INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_stories_key ON stories(story_key);

-- Spieler einer Vereinskarte "Spieltagskader" (back = kommt aus Verletzung/Reha zurück)
CREATE TABLE IF NOT EXISTS story_players (
    story_id TEXT NOT NULL,
    player_id TEXT NOT NULL,
    back INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (story_id, player_id)
);

-- Artikel-Adressen aus Vereins-Sitemaps, die schon bekannt sind (nur neue werden abgerufen)
CREATE TABLE IF NOT EXISTS seen_urls (
    source_id TEXT NOT NULL,
    url TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    fetched INTEGER NOT NULL DEFAULT 0,   -- 1 = Artikel wurde abgerufen, 0 = beim ersten Lauf nur gemerkt
    PRIMARY KEY (source_id, url)
);

-- Befunde aus Quellen mit niedrigem Vertrauen (Fanseiten), die noch auf eine zweite,
-- unabhängige Quelle warten. Erst dann wird daraus eine Karte.
CREATE TABLE IF NOT EXISTS pending_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    story_key TEXT NOT NULL,
    status TEXT NOT NULL,
    negated INTEGER NOT NULL DEFAULT 0,
    finding TEXT NOT NULL,           -- Befund als JSON
    who TEXT NOT NULL,
    published_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS story_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    story_id TEXT NOT NULL,
    at TEXT NOT NULL,
    status TEXT NOT NULL,
    negated INTEGER NOT NULL DEFAULT 0,
    speculative INTEGER NOT NULL DEFAULT 0,
    symbol TEXT NOT NULL,
    item_id INTEGER
);

CREATE TABLE IF NOT EXISTS story_sources (
    story_id TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    url TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (story_id, item_id)
);

-- Jede Entscheidung des Systems mit Begründung (Grundlage fürs Lernen).
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    player_id TEXT,
    decision TEXT NOT NULL,          -- neu | update | duplikat | aufgewaermt | irrelevant | unklar
    reason TEXT NOT NULL,
    story_id TEXT,
    created_at TEXT NOT NULL
);

-- KI-Auswertung (llm.py): Ergebnis je Meldung und ob es mit den Regeln übereinstimmt
CREATE TABLE IF NOT EXISTS llm_reviews (
    item_id INTEGER PRIMARY KEY,
    model TEXT NOT NULL,
    result TEXT NOT NULL,            -- JSON: [{player_id, status, verneint, vermutung, detail}]
    agree INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS corrections (
    hash TEXT PRIMARY KEY,
    story_id TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT,
    reason TEXT,
    date TEXT,
    first_seen TEXT NOT NULL
);

-- Fehlerprotokoll: manuelle Korrekturen und (ab 0.4) automatisch erkannte Fehler.
CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,              -- "manuell" | "automatisch"
    story_id TEXT,
    item_id INTEGER,
    field TEXT,
    was TEXT,
    correct TEXT,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fixtures (
    id TEXT PRIMARY KEY,
    competition TEXT NOT NULL,
    kickoff_utc TEXT NOT NULL,
    home_club TEXT,
    away_club TEXT,
    home_name TEXT,
    away_name TEXT,
    finished INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS source_health (
    source_id TEXT PRIMARY KEY,
    last_attempt TEXT,
    last_success TEXT,
    last_items INTEGER,
    last_new_items INTEGER,
    last_error TEXT
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


# Spalten, die nach Version 0.1 dazugekommen sind (ältere Datenbanken werden ergänzt).
ADDED_COLUMNS = {
    "stories": {"label": "TEXT NOT NULL DEFAULT ''", "detail": "TEXT NOT NULL DEFAULT ''"},
    "story_events": {"label": "TEXT NOT NULL DEFAULT ''", "detail": "TEXT NOT NULL DEFAULT ''"},
    "source_health": {"first_attempt": "TEXT"},
    "decisions": {"status": "TEXT NOT NULL DEFAULT ''"},
    "fixtures": {"matchday": "INTEGER", "home_goals": "INTEGER", "away_goals": "INTEGER"},
    "llm_reviews": {"regeln": "TEXT", "roh": "TEXT"},   # roh: Original-Antwort der KI (zur Fehlersuche)       # Regel-Ergebnis [[spieler, status], ...] zum Zeitpunkt der KI-Prüfung
}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in ADDED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in cols.items():
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
