"""Baut die statische Website (site/index.html + data.json).

Rechtlich wichtig: Angezeigt werden nur eigene Faktenzeilen und Links.
Keine Original-Überschriften, keine Teaser, keine Bilder.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from urllib.parse import quote, urlencode
from xml.sax.saxutils import escape as xml_escape
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from .config import ROOT, Club, Rules, Source
from .corrections import Overrides
from .timeutil import berlin_date, berlin_short, iso, parse_iso

SYMBOL_CLASS = {"↑": "up", "↓": "down", "→": "neutral", "?": "unclear"}
SYMBOL_TEXT = {"↑": "gut", "↓": "schlecht", "→": "neutral", "?": "unklar"}
CATEGORY_LABEL = {
    "verfuegbarkeit": "Verletzung & Training",
    "sperre": "Sperre",
    "transfer": "Transfer",
    "trainer": "Trainer",
    "kader": "Kader",
    "sonstiges": "Sonstiges",
}
NEGATED_LABEL = {
    "kader": "Nicht im Kader",
    "mannschaftstraining": "Nicht im Mannschaftstraining",
    "lauftraining": "Noch kein Lauftraining",
    "reha": "Noch keine Reha",
    "sperre_abgesessen": "Weiter gesperrt",
    "ausfall": "Entwarnung",
    "sperre": "Nicht gesperrt",
    "fraglich": "Einsatz nicht gefährdet",
    "verletzt": "Nicht verletzt",
    "verletzt_ausgewechselt": "Entwarnung",
}


SQUAD_LABEL = "Spieltagskader"
SQUAD_LABELS = {"kaderliste": SQUAD_LABEL, "startelf": "Startelf"}


# Labels, die die Vermutung schon ausdrücken (kein zusätzliches "?")
SPECULATIVE_LABELS = {"Transfergerücht"}


def status_label(status: str, negated: bool, speculative: bool, rules: Rules, specific: str = "") -> str:
    if status in SQUAD_LABELS:
        return SQUAD_LABELS[status]
    if negated:
        label = NEGATED_LABEL.get(status, "Nicht: " + (rules.status(status).label if rules.status(status) else status))
    elif specific:
        label = specific
    elif status == "kader" and speculative:
        return "Vor Kaderrückkehr"            # vermutete Rückkehr (Korrektur #6 Olise)
    else:
        rule = rules.status(status)
        label = rule.label if rule else status
    return label + "?" if speculative and label not in SPECULATIVE_LABELS else label


def _relative(dt: datetime, now: datetime) -> str:
    mins = int((now - dt).total_seconds() // 60)
    if mins < 1:
        return "gerade eben"
    if mins < 60:
        return f"vor {mins} Min."
    if mins < 60 * 24:
        return f"vor {mins // 60} Std."
    days = mins // (60 * 24)
    return "vor 1 Tag" if days == 1 else f"vor {days} Tagen"


# Status, die sich auf ein bestimmtes Spiel beziehen ("fraglich fürs Wochenende").
# Sie gelten für das erste Spiel nach der Meldung; danach sind sie überholt.
MATCH_BOUND = {"fraglich", "kader", "kaderliste", "startelf"}
PAST_MATCH_VISIBLE = timedelta(hours=48)     # so lange bleibt eine überholte Karte (ausgegraut) sichtbar


def _first_match_after(conn: sqlite3.Connection, club_id: str | None, after: datetime):
    if not club_id:
        return None
    return conn.execute(
        """SELECT * FROM fixtures WHERE competition = 'Bundesliga' AND (home_club = ? OR away_club = ?) AND kickoff_utc > ?
           ORDER BY kickoff_utc LIMIT 1""",
        (club_id, club_id, iso(after)),
    ).fetchone()


def _match_text(row, club_id: str, clubs: dict[str, Club], now: datetime) -> str:
    home = row["home_club"] == club_id
    other_id = row["away_club"] if home else row["home_club"]
    other = clubs[other_id].name if other_id in clubs else (row["away_name"] if home else row["home_name"])
    when = parse_iso(row["kickoff_utc"])
    when_txt = berlin_short(when) if 0 <= (when - now).days < 6 else f"{berlin_date(when)} {berlin_short(when)}"
    return f"{'vs.' if home else 'bei'} {other} · {when_txt}"


def _next_match(conn: sqlite3.Connection, club_id: str | None, clubs: dict[str, Club], now: datetime) -> str:
    row = _first_match_after(conn, club_id, now)
    return _match_text(row, club_id, clubs, now) if row else ""


def match_info(conn, status: str, club_id: str | None, info_at: datetime, clubs: dict[str, Club],
               now: datetime) -> tuple[str, str, bool, bool]:
    """(Beschriftung, Spieltext, überholt?, ausblenden?) für die Spielzeile einer Karte."""
    if not club_id:
        return "", "", False, False
    if status in MATCH_BOUND:
        row = _first_match_after(conn, club_id, info_at)
        if row:
            kickoff = parse_iso(row["kickoff_utc"])
            text = _match_text(row, club_id, clubs, now)
            if kickoff <= now:
                return "Betraf", text, True, now - kickoff > PAST_MATCH_VISIBLE
            return "Für das Spiel", text, False, False
    text = _next_match(conn, club_id, clubs, now)
    return ("Nächstes Spiel", text, False, False) if text else ("", "", False, False)


def collect(conn, clubs: list[Club], sources: list[Source], rules: Rules, ov: Overrides,
            players: dict[str, str], now: datetime) -> list[dict]:
    club_map = {c.id: c for c in clubs}
    allowed = {s.id for s in sources if s.allowed}
    source_names = {s.id: s.name for s in sources}

    stories = conn.execute("SELECT * FROM stories WHERE archived = 0 ORDER BY updated_at DESC").fetchall()
    merged_sources: dict[str, list] = {}
    for sid, target in ov.merged_into.items():
        merged_sources.setdefault(target, []).append(sid)

    out = []
    for st in stories:
        sid = st["id"]
        if sid in ov.hidden:
            continue
        ids = [sid] + merged_sources.get(sid, [])
        qmarks = ",".join("?" * len(ids))
        src_rows = conn.execute(
            f"SELECT DISTINCT source_id, url FROM story_sources WHERE story_id IN ({qmarks}) ORDER BY added_at", ids
        ).fetchall()
        src = [r for r in src_rows if r["source_id"] in allowed]
        if not src:                           # nur gesperrte Quellen -> nicht anzeigen (Notschalter)
            continue

        player_id = ov.player.get(sid, st["player_id"])
        who = players.get(player_id, "") if player_id else ""
        club = club_map.get(st["club_id"])
        show_club = bool(who)
        if not who:                           # Vereinsthema (z. B. Trainerwechsel): Verein vorne
            who = club.name if club else ""
        symbol = ov.symbol.get(sid, st["symbol"])
        status_key = ov.status.get(sid, st["status"])
        corrected = sid in ov.status
        label = status_label(status_key, bool(st["negated"]) and not corrected,
                             bool(st["speculative"]) and not corrected, rules,
                             "" if corrected else st["label"])
        detail = "" if corrected else st["detail"]
        if sid in ov.label:                   # eigener Anzeigetext aus Andis Korrektur
            label = ov.label[sid]
        if sid in ov.detail:                  # eigene Detailzeile aus Andis Korrektur
            detail = ov.detail[sid]

        events = conn.execute("SELECT * FROM story_events WHERE story_id = ? ORDER BY at", (sid,)).fetchall()
        history = [
            {
                "date": berlin_date(parse_iso(e["at"])),
                "symbol": e["symbol"],
                "cls": SYMBOL_CLASS.get(e["symbol"], "unclear"),
                "label": status_label(e["status"], bool(e["negated"]), bool(e["speculative"]), rules, e["label"])
                         + (f" · {e['detail']}" if e["detail"] else ""),
            }
            for e in events
        ]
        match_label, match_text, past, hide = match_info(
            conn, status_key, st["club_id"], parse_iso(st["last_info_at"]), club_map, now)
        if hide:
            continue
        squad = []
        if st["status"] in SQUAD_LABELS:
            rows = conn.execute("SELECT player_id, back FROM story_players WHERE story_id = ?", (sid,)).fetchall()
            squad = sorted(
                ({"name": players.get(r["player_id"], r["player_id"]), "returning": bool(r["back"])} for r in rows),
                key=lambda x: (not x["returning"], x["name"].split()[-1]),
            )
            label = SQUAD_LABELS[st["status"]] if st["status"] == "startelf" else f"{SQUAD_LABEL} ({len(squad)} Spieler)"
        updated = parse_iso(st["updated_at"])
        out.append(
            {
                "id": sid,
                "symbol": symbol,
                "symbol_cls": SYMBOL_CLASS.get(symbol, "unclear"),
                "symbol_text": SYMBOL_TEXT.get(symbol, "unklar"),
                "who": who,
                "label": label,
                "detail": detail,
                "fix_url": correction_url(sid, who, label, symbol, detail),
                "club_id": club.id if club else "",
                "club": club.name if club else "",
                "show_club": show_club,
                "color": club.color if club else "#888888",
                "category": st["category"],
                "category_label": CATEGORY_LABEL.get(st["category"], st["category"]),
                "match_label": match_label,
                "match_text": match_text,
                "past": past,
                "squad": squad,
                "squad_title": "Aufstellung" if st["status"] == "startelf" else "Kader",
                "updated_iso": iso(updated),
                "updated_rel": _relative(updated, now),
                "history": history,
                "sources": [{"name": source_names.get(r["source_id"], r["source_id"]), "url": r["url"]} for r in src],
            }
        )
    return out


def health(conn, sources: list[Source], rules: Rules, now: datetime) -> list[dict]:
    warn_after = timedelta(hours=float(rules.thresholds.get("health_warn_hours", 48)))
    rows = {r["source_id"]: r for r in conn.execute("SELECT * FROM source_health").fetchall()}
    out = []
    for s in sources:
        if not s.allowed or s.type == "suchlink":
            continue
        r = rows.get(s.id)
        last_ok = parse_iso(r["last_success"]) if r and r["last_success"] else None
        if last_ok is not None:
            stale = now - last_ok > warn_after
        else:
            # Neue Quelle, die noch nie geliefert hat: erst nach der Warnfrist melden
            first = r["first_attempt"] if r and "first_attempt" in r.keys() else None
            stale = bool(first) and now - parse_iso(first) > warn_after
        out.append(
            {
                "name": s.name,
                "ok": not stale,
                "last_ok": _relative(last_ok, now) if last_ok else "noch nie",
                "error": (r["last_error"] or "") if r else "",
            }
        )
    return out


REPO = os.environ.get("GITHUB_REPOSITORY", "kickfeed-app/feed")


def correction_url(story_id: str, who: str, label: str, symbol: str, detail: str = "") -> str:
    """Link zum vorausgefüllten Korrektur-Formular (GitHub-Issue) für eine Karte."""
    now_txt = f"{symbol} {who} · {label}" + (f" · {detail}" if detail else "")
    params = {"template": "korrektur.yml", "title": f"Korrektur: {who} · {label}",
              "story": story_id, "aktuell": now_txt}
    return f"https://github.com/{REPO}/issues/new?{urlencode(params)}"


def _asset_version() -> str:
    """Kurzer Fingerabdruck von CSS/JS: neue Version -> Browser lädt sie neu statt aus dem Speicher."""
    h = hashlib.sha1()
    for name in ("style.css", "app.js"):
        h.update((ROOT / "static" / name).read_bytes())
    return h.hexdigest()[:10]


COVERAGE_DAYS = 7
USED_DECISIONS = ("neu", "update", "duplikat")


def coverage(conn, clubs: list[Club], sources: list[Source], now: datetime, days: int = COVERAGE_DAYS) -> dict:
    """Abdeckung der letzten Tage (nur im Admin-Modus sichtbar): Karten pro Verein, Ertrag pro Quelle."""
    cutoff = iso(now - timedelta(days=days))
    by_club = []
    for c in clubs:
        cards = conn.execute("SELECT COUNT(*) FROM stories WHERE club_id = ? AND updated_at >= ?",
                             (c.id, cutoff)).fetchone()[0]
        updates = conn.execute(
            """SELECT COUNT(*) FROM story_events e JOIN stories s ON s.id = e.story_id
               WHERE s.club_id = ? AND e.at >= ?""", (c.id, cutoff)).fetchone()[0]
        by_club.append({"name": c.name, "cards": cards, "updates": updates})
    by_club.sort(key=lambda r: (r["cards"], r["updates"], r["name"]))
    by_source = []
    for src in sources:
        if not src.allowed or src.type in ("suchlink", "openligadb"):
            continue
        items = conn.execute("SELECT COUNT(*) FROM raw_items WHERE source_id = ? AND published_at >= ?",
                             (src.id, cutoff)).fetchone()[0]
        used = conn.execute(
            f"""SELECT COUNT(DISTINCT d.item_id) FROM decisions d JOIN raw_items r ON r.id = d.item_id
                WHERE r.source_id = ? AND r.published_at >= ?
                  AND d.decision IN ({",".join("?" * len(USED_DECISIONS))})""",
            (src.id, cutoff, *USED_DECISIONS)).fetchone()[0]
        by_source.append({"name": src.name, "count": items, "used": used})
    by_source.sort(key=lambda r: (-r["used"], -r["count"], r["name"]))
    return {"days": days, "clubs": by_club, "sources": by_source}


HEX = re.compile(r"#[0-9A-Fa-f]{3,8}")

# Gezeichnete Symbole (Pfad um den Mittelpunkt 0,0, ca. 16 px hoch). Schriftzeichen wie ♥ oder ⚒ sehen
# je nach Handy anders aus oder werden zu bunten Emojis, deshalb selbst gezeichnet.
SYMBOL_PATHS = {
    "herz": "M0 6 C-9 0 -8 -7 -4 -7 C-2 -7 -1 -6 0 -4 C1 -6 2 -7 4 -7 C8 -7 9 0 0 6 Z",
    "stern": "M0 -8 L2.3 -2.5 L8 -2.5 L3.5 1 L5.2 7 L0 3.5 L-5.2 7 L-3.5 1 L-8 -2.5 L-2.3 -2.5 Z",
    "raute": "M0 -8 L7 0 L0 8 L-7 0 Z",
    # Schlägel und Eisen (Bergbau): zwei gekreuzte Stiele mit Köpfen
    "schlaegel": "M-6.5 -5 L-4 -7.5 L6.5 3 L5.8 7 L2.8 6.2 Z M3.5 -8 L7.5 -4 L5 -1.5 L3.6 -2.9 L-4.8 5.5 "
                 "L-6.6 3.7 L1.8 -4.7 L0.9 -5.6 Z",
    "fisch": "M-8 0 C-5 -5.5 3 -5.5 5 0 C3 5.5 -5 5.5 -8 0 Z M4.5 0 L9 -4.5 L9 4.5 Z "
             "M-4.6 -1.6 m-1 0 a1 1 0 1 0 2 0 a1 1 0 1 0 -2 0",
    "narrenkappe": "M-7 6 L7 6 L7 3.5 C5.5 0 5.5 -4 8 -6 C4 -5.5 2 -3 1 0 C0.5 -3 0.5 -6 0 -8 C-0.5 -6 -0.5 -3 -1 0 "
                   "C-2 -3 -4 -5.5 -8 -6 C-5.5 -4 -5.5 0 -7 3.5 Z M8 -6.5 m-1.6 0 a1.6 1.6 0 1 0 3.2 0 "
                   "a1.6 1.6 0 1 0 -3.2 0 M0 -8.5 m-1.6 0 a1.6 1.6 0 1 0 3.2 0 a1.6 1.6 0 1 0 -3.2 0 "
                   "M-8 -6.5 m-1.6 0 a1.6 1.6 0 1 0 3.2 0 a1.6 1.6 0 1 0 -3.2 0",
    "banane": "M-9 -4.5 C-8 6 5 8.5 9 1 L8.6 -1.2 C4 3 -3.5 2.2 -5.6 -5 Z M8.6 0 L10 -2.6 L8.6 -3.2 L7.4 -0.6 Z",
    "geissbock": "M-3.5 -3 L3.5 -3 L3 3.5 L1.2 5.5 L0 8.5 L-1.2 5.5 L-3 3.5 Z "
                 "M-2.8 -3.2 C-8 -3.5 -9 -9 -4.5 -8.5 C-6.5 -7.3 -5.8 -5.3 -1.8 -4.6 Z "
                 "M2.8 -3.2 C8 -3.5 9 -9 4.5 -8.5 C6.5 -7.3 5.8 -5.3 1.8 -4.6 Z "
                 "M-3.4 -1.8 L-8 -0.8 L-3.3 0.6 Z M3.4 -1.8 L8 -0.8 L3.3 0.6 Z",
    "dino": "M-9.5 4 C-9.5 0 -5.5 -1 -2 -1 C0.5 -1 2 -2.5 3 -5.5 C3.6 -7.5 5.2 -8.5 7 -8 L9 -7.2 L7 -6 "
            "C5.8 -5.8 5.2 -4.8 5.2 -3 C5.2 1 4.2 3 3.2 4 L3.2 7.5 L1.5 7.5 L1.5 4.6 L-3.2 4.6 L-3.2 7.5 "
            "L-4.9 7.5 L-4.9 4.6 C-6.5 4.6 -7.5 5 -9.5 4 Z",
    "haus": "M-6.5 8 L-6.5 -1 L0 -7.5 L6.5 -1 L6.5 8 Z M-1.6 8 L-1.6 3 L1.6 3 L1.6 8 Z "
            "M3.2 -5 L3.2 -8 L5 -8 L5 -3.3 Z",
    "bulle": "M-3.2 -3 L3.2 -3 L3.6 2 C3.6 5 2 6.5 0 6.5 C-2 6.5 -3.6 5 -3.6 2 Z "
             "M-3 -2.8 C-6.5 -3 -8.5 -5.5 -9 -8.5 C-7 -6.5 -5.2 -5.8 -2.8 -5.6 Z "
             "M3 -2.8 C6.5 -3 8.5 -5.5 9 -8.5 C7 -6.5 5.2 -5.8 2.8 -5.6 Z "
             "M-3.3 -1.8 L-7 -0.2 L-3.4 1 Z M3.3 -1.8 L7 -0.2 L3.4 1 Z",
    "tablette": "M-7.5 -2.8 L0 -2.8 L0 2.8 L-7.5 2.8 A2.8 2.8 0 0 1 -7.5 -2.8 Z "
                "M0.8 -2.8 L7.5 -2.8 A2.8 2.8 0 0 1 7.5 2.8 L0.8 2.8 Z",
    "pferd": "M-3.5 8 L-4.2 2 C-5 -1.5 -4 -5 -1 -7 L0 -9.5 L1.2 -7.2 C3.5 -7 5.5 -5 7.5 -2 "
             "C8.5 -0.5 7.5 1.5 5.8 0.8 L3 -0.3 C2 1.5 2 4.5 3 8 Z",
    "zirbel": "M0 -8.5 C4.2 -6.5 5.2 -1.5 4.2 2.5 C3.2 5.5 1.2 6.5 0 6.5 C-1.2 6.5 -3.2 5.5 -4.2 2.5 "
              "C-5.2 -1.5 -4.2 -6.5 0 -8.5 Z M-3.5 8.8 L3.5 8.8 L2.4 7.2 L-2.4 7.2 Z M-1.5 -5.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M1.5 -5.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M-3 -2.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M0 -2.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M3 -2.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M-1.5 0.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M1.5 0.5 l1 1.3 l-1 1.3 l-1 -1.3 Z M0 3.3 l1 1.3 l-1 1.3 l-1 -1.3 Z",
    "sportwagen": "M-10 3 L-10 1.2 C-9 0.3 -7 0 -4 -0.4 L-0.5 -2.6 C1.5 -3.1 4 -2.8 5.5 -1.4 L9.4 -0.2 C10.2 0.3 10.2 2 9.8 3 Z M-5.6 3.2 m-2.1 0 a2.1 2.1 0 1 0 4.2 0 a2.1 2.1 0 1 0 -4.2 0 M5.4 3.2 m-2.1 0 a2.1 2.1 0 1 0 4.2 0 a2.1 2.1 0 1 0 -4.2 0",
}
SYMBOL_ROTATE = {"tablette": -35}


def motto_background(text: str, color: str, symbol: str = "", symbol_color: str = "#FFD400",
                     opacity: float = 0.11) -> str:
    """Nahtlose SVG-Kachel als data-URL: Vereinsmotto waagerecht, Reihen versetzt,
    optional ein Symbol in jeder Lücke (mit dünnem schwarzem Rand, z. B. "$" oder "herz").

    Die Kachelbreite richtet sich nach der Länge des Mottos. Die Schräglage kommt per CSS
    (gedrehtes ::before), so wird nichts an Kachelrändern abgeschnitten."""
    t = xml_escape(text)
    tw = max(40, round(len(text) * 14.5))   # Textbreite fest (textLength), damit die Kachel nahtlos ist
    gap = 30 if symbol else 26
    w, h = tw + gap, 40
    row = f'<text y="{{y}}" x="{{x}}" textLength="{tw}" lengthAdjust="spacingAndGlyphs">{t}</text>'
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<g fill="{xml_escape(color)}" fill-opacity="{opacity}" '
        'font-family="Arial Black,Arial,Helvetica,sans-serif" font-weight="900" font-size="15">',
        row.format(x=0, y=16), row.format(x=w // 2, y=36), row.format(x=w // 2 - w, y=36),
        "</g>",
    ]
    if symbol:
        mid = tw + gap / 2                   # Mitte der Lücke hinter dem Schriftzug
        spots = [(mid, 17), (mid + w // 2 - w, 37), (mid + w // 2, 37)]
        style = (f'fill="{xml_escape(symbol_color)}" stroke="#000" stroke-width="0.7" '
                 'font-family="Arial Black,Arial,Helvetica,sans-serif" font-weight="900" font-size="17" '
                 'text-anchor="middle"')
        parts.append('<g opacity="0.3">')     # dezent, nicht grell (Andi, 01.12.)
        for x, y in spots:
            if symbol == "$":
                # Strich selbst zeichnen: im Schriftzeichen ist er zu dünn und wirkt wie ein "S"
                parts.append(f'<rect x="{x - 1.3}" y="{y - 16}" width="2.6" height="19" rx="0.8" {style}/>')
                parts.append(f'<text x="{x}" y="{y}" {style}>S</text>')
            elif symbol in SYMBOL_PATHS:
                rot = f" rotate({SYMBOL_ROTATE[symbol]})" if symbol in SYMBOL_ROTATE else ""
                parts.append(f'<path transform="translate({x} {y - 6}){rot}" fill-rule="evenodd" '
                             f'd="{SYMBOL_PATHS[symbol]}" {style}/>')
            else:
                parts.append(f'<text x="{x}" y="{y}" {style}>{xml_escape(symbol)}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return "data:image/svg+xml," + quote("".join(parts), safe="")


def club_backgrounds(clubs) -> Markup:
    """CSS für Vereine mit Motto (z. B. Bayern: MIA SAN MIA quer im Hintergrund der Karte).
    Eigene Schriftfarbe für hell/dunkel möglich (z. B. BVB: schwarz auf hell, gelb auf dunkel)."""
    light, dark = [], []
    for c in clubs:
        if not (c.motto and re.fullmatch(r"[a-z0-9]+", c.id) and HEX.fullmatch(c.color)):
            continue
        sym_color = c.motto_symbol_color if HEX.fullmatch(c.motto_symbol_color) else "#FFD400"
        col = c.motto_color if HEX.fullmatch(c.motto_color or "") else c.color
        light.append(f'.card[data-club="{c.id}"]{{--motto:url("{motto_background(c.motto, col, c.motto_symbol, sym_color)}")}}')
        col_dark = c.motto_color_dark if HEX.fullmatch(c.motto_color_dark or "") else None
        if col_dark:
            dark.append(f'.card[data-club="{c.id}"]{{--motto:url("{motto_background(c.motto, col_dark, c.motto_symbol, sym_color, 0.14)}")}}')
    css = "\n".join(light)
    if dark:
        css += "\n@media (prefers-color-scheme: dark){" + "\n".join(dark) + "}"
    return Markup(css)


def build(conn, clubs, sources, rules, ov, players, now: datetime, out_dir: Path, demo: bool = False) -> Path:
    stories = collect(conn, clubs, sources, rules, ov, players, now)
    src_health = health(conn, sources, rules, now)
    cov = coverage(conn, clubs, sources, now)
    from . import llm
    ki = llm.disagreements(conn, now, names=players, rules=rules)
    ki["modus"] = llm.settings(rules)["modus"]
    ki["wartet"] = conn.execute("SELECT COUNT(*) FROM pending_findings").fetchone()[0]
    src_names = {s.id: s.name for s in sources}
    for d in ki["uneinig"]:
        d["quelle"] = src_names.get(d["quelle"], d["quelle"])
    present_clubs = [c for c in clubs if any(s["club_id"] == c.id for s in stories)]
    present_cats = [(k, v) for k, v in CATEGORY_LABEL.items() if any(s["category"] == k for s in stories)]

    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    html = env.get_template("index.html").render(
        stories=stories,
        clubs=present_clubs,
        categories=present_cats,
        health=src_health,
        coverage=cov,
        ki=ki,
        asset_v=_asset_version(),
        club_css=club_backgrounds(clubs),
        warnings=[h for h in src_health if not h["ok"]],
        generated_iso=iso(now),
        generated_txt=f"{berlin_date(now)} {berlin_short(now)}",
        demo=demo,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    from . import ratings
    teams = ratings.team_ratings(conn, clubs, now)
    for t in teams:
        t["level"] = ratings.level(t["rating"])
        t["rating_txt"] = f"{t['rating']:.1f}".replace(".", ",")
        for g in t["next"]:
            g["level"] = ratings.level(g["rating"])
    (out_dir / "spielplan.html").write_text(env.get_template("spielplan.html").render(
        teams=teams, fatigue=ratings.fatigue_ranking(teams), next_games=ratings.NEXT_GAMES, form_games=ratings.FORM_GAMES, asset_v=_asset_version(),
        generated_iso=iso(now), generated_txt=f"{berlin_date(now)} {berlin_short(now)}"), encoding="utf-8")
    public = [{k: v for k, v in s.items() if k != "updated_rel"} for s in stories]
    (out_dir / "data.json").write_text(
        json.dumps({"generated": iso(now), "stories": public}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    static_out = out_dir / "static"
    if static_out.exists():
        shutil.rmtree(static_out)
    shutil.copytree(ROOT / "static", static_out)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    return out_dir / "index.html"
