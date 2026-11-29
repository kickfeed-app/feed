"""Baut die statische Website (site/index.html + data.json).

Rechtlich wichtig: Angezeigt werden nur eigene Faktenzeilen und Links.
Keine Original-Überschriften, keine Teaser, keine Bilder.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote_plus

from jinja2 import Environment, FileSystemLoader, select_autoescape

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
}


SQUAD_LABEL = "Spieltagskader"


# Labels, die die Vermutung schon ausdrücken (kein zusätzliches "?")
SPECULATIVE_LABELS = {"Transfergerücht"}


def status_label(status: str, negated: bool, speculative: bool, rules: Rules, specific: str = "") -> str:
    if status == "kaderliste":
        return SQUAD_LABEL
    if negated:
        label = NEGATED_LABEL.get(status, "Nicht: " + (rules.status(status).label if rules.status(status) else status))
    elif specific:
        label = specific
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


def _next_match(conn: sqlite3.Connection, club_id: str | None, clubs: dict[str, Club], now: datetime) -> str:
    if not club_id:
        return ""
    row = conn.execute(
        """SELECT * FROM fixtures WHERE (home_club = ? OR away_club = ?) AND kickoff_utc > ?
           ORDER BY kickoff_utc LIMIT 1""",
        (club_id, club_id, iso(now)),
    ).fetchone()
    if not row:
        return ""
    home = row["home_club"] == club_id
    other_id = row["away_club"] if home else row["home_club"]
    other = clubs[other_id].name if other_id in clubs else (row["away_name"] if home else row["home_name"])
    when = parse_iso(row["kickoff_utc"])
    days_away = (when - now).days
    when_txt = berlin_short(when) if days_away < 6 else f"{berlin_date(when)} {berlin_short(when)}"
    return f"{'vs.' if home else 'bei'} {other} · {when_txt}"


def collect(conn, clubs: list[Club], sources: list[Source], rules: Rules, ov: Overrides,
            players: dict[str, str], now: datetime) -> list[dict]:
    club_map = {c.id: c for c in clubs}
    allowed = {s.id for s in sources if s.allowed}
    source_names = {s.id: s.name for s in sources}
    search_sources = [s for s in sources if s.type == "suchlink" and s.raw.get("search_url")]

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
        squad = []
        if st["status"] == "kaderliste":
            rows = conn.execute("SELECT player_id, back FROM story_players WHERE story_id = ?", (sid,)).fetchall()
            squad = sorted(
                ({"name": players.get(r["player_id"], r["player_id"]), "returning": bool(r["back"])} for r in rows),
                key=lambda x: (not x["returning"], x["name"].split()[-1]),
            )
            label = f"{SQUAD_LABEL} ({len(squad)} Spieler)"
        query = quote_plus(f"{who} {club.name if club else ''}".strip())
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
                "club_id": club.id if club else "",
                "club": club.name if club else "",
                "show_club": show_club,
                "color": club.color if club else "#888888",
                "category": st["category"],
                "category_label": CATEGORY_LABEL.get(st["category"], st["category"]),
                "next_match": "" if squad else _next_match(conn, st["club_id"], club_map, now),
                "squad": squad,
                "updated_iso": iso(updated),
                "updated_rel": _relative(updated, now),
                "history": history,
                "sources": [{"name": source_names.get(r["source_id"], r["source_id"]), "url": r["url"]} for r in src],
                "search": [
                    {"name": s.name, "url": s.raw["search_url"].replace("{query}", query)}
                    for s in search_sources
                ],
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
        stale = last_ok is None or now - last_ok > warn_after
        out.append(
            {
                "name": s.name,
                "ok": not stale,
                "last_ok": _relative(last_ok, now) if last_ok else "noch nie",
                "error": (r["last_error"] or "") if r else "",
            }
        )
    return out


def build(conn, clubs, sources, rules, ov, players, now: datetime, out_dir: Path, demo: bool = False) -> Path:
    stories = collect(conn, clubs, sources, rules, ov, players, now)
    src_health = health(conn, sources, rules, now)
    present_clubs = [c for c in clubs if any(s["club_id"] == c.id for s in stories)]
    present_cats = [(k, v) for k, v in CATEGORY_LABEL.items() if any(s["category"] == k for s in stories)]

    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    html = env.get_template("index.html").render(
        stories=stories,
        clubs=present_clubs,
        categories=present_cats,
        health=src_health,
        warnings=[h for h in src_health if not h["ok"]],
        generated_iso=iso(now),
        generated_txt=f"{berlin_date(now)} {berlin_short(now)}",
        demo=demo,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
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
