"""Bluesky-Suche: Welche Konten posten brauchbare Meldungen zu welchem Verein?

Für jeden Verein werden über die offene Bluesky-API (ohne Anmeldung) Konten gesucht
(offizielle Accounts, Spiegel-Bots, Fanseiten, News-Kanäle). Von jedem Kandidaten werden
die letzten Posts mit unserer eigenen Auswertung geprüft: Wie viele hätten eine Karte ergeben?

Ergebnis: Markdown-Bericht + JSON (als Artefakt des Workflows "Bluesky-Konten suchen").
Nur lesend, ändert nichts an Quellen oder Feed.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import timedelta
from pathlib import Path

from .extract import analyze
from .fetchers import http
from .fetchers.bluesky import parse
from .text import fold
from .timeutil import now_utc, parse_iso

log = logging.getLogger(__name__)

SEARCH = "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActors"
FEED = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
DAYS = 30
BOT_WORDS = ("bot", "übernommen", "uebernommen", "klone", "spiegel", "mirror", "twitter", "von x", "x posts",
             "automatisch", "automated", "brid.gy", "bulinews", "collabfc")
FAN_WORDS = ("fan", "inoffiziell", "unofficial", "not the official", "nicht offiziell", "podcast", "blog", "fanclub")


def kind_of(actor: dict, club) -> str:
    text = fold(" ".join([actor.get("handle", ""), actor.get("displayName", ""), actor.get("description", "")]))
    if any(fold(w) in text for w in BOT_WORDS):
        return "bot"
    if any(fold(w) in text for w in FAN_WORDS):
        return "fan"
    if club.bluesky and actor.get("handle") == club.bluesky:
        return "offiziell"
    if "offiziell" in text or "official" in text:
        return "offiziell?"
    return "unklar"


def mentions_club(actor: dict, club) -> bool:
    text = fold(" ".join([actor.get("handle", ""), actor.get("displayName", ""), actor.get("description", "")]))
    names = [club.name] + list(club.aliases)
    # nur eindeutige Namen (kurze wie "Union", "Eintracht" oder Städte allein reichen nicht)
    strong = [n for n in names if len(n) >= 6 and " " in n or n.isupper() and len(n) >= 3]
    return any(fold(n) in text for n in strong or names)


def candidates(club, limit_per_club: int = 15) -> list[dict]:
    seen, out = set(), []
    queries = [club.name] + [a for a in club.aliases if a != club.name][:2]
    for q in queries:
        try:
            data = http.get(SEARCH, params={"q": q, "limit": 40}, check_robots=False).json()
        except Exception as exc:                       # Suche fehlgeschlagen: nächste Anfrage
            log.warning("Suche %r: %s", q, exc)
            continue
        for a in data.get("actors", []):
            h = a.get("handle", "")
            if h and h not in seen and h != "handle.invalid" and mentions_club(a, club):
                seen.add(h)
                out.append(a)
        time.sleep(0.3)
    return out[:limit_per_club]


def score_items(items, club_id, index, rules, now) -> dict:
    since = now - timedelta(days=DAYS)
    recent = [it for it in items if parse_iso(it.published_at) >= since]
    examples, relevant = [], 0
    for it in recent:
        a = analyze(it.title, it.body, index, rules, club_id)
        if a.decision == "relevant" and a.findings:
            relevant += 1
            if len(examples) < 5:
                f = a.findings[0]
                name = index.players[f.player_id].name if f.player_id and f.player_id in index.players else f.club_id
                examples.append(f"{it.published_at[:10]} {name}: {f.status}")
    oldest = min((it.published_at for it in items), default="")[:10]
    return {"posts": len(items), "seit": oldest, "posts_30t": len(recent), "relevant_30t": relevant,
            "letzter_post": max((it.published_at for it in items), default="")[:10], "beispiele": examples}


# Mastodon-Kandidaten: Spiegel von X-Konten (sportsbots.xyz) und Fediverse-Konten. (Konto, Verein oder None)
MASTODON_CANDIDATES = [
    ("FCBayern@sportsbots.xyz", "fcb"), ("BVB@sportsbots.xyz", "bvb"), ("bayer04fussball@sportsbots.xyz", "b04"),
    ("DieRotenBullen@sportsbots.xyz", "rbl"), ("Eintracht@sportsbots.xyz", "sge"), ("VfB@sportsbots.xyz", "vfb"),
    ("werderbremen@sportsbots.xyz", "svw"), ("scfreiburg@sportsbots.xyz", "scf"), ("1FSVMainz05@sportsbots.xyz", "m05"),
    ("fcunion@sportsbots.xyz", "fcu"), ("fckoeln@sportsbots.xyz", "koe"), ("HSV@sportsbots.xyz", "hsv"),
    ("tsghoffenheim@sportsbots.xyz", "tsg"), ("borussia@sportsbots.xyz", "bmg"), ("FCAugsburg@sportsbots.xyz", "fca"),
    ("s04@sportsbots.xyz", "s04"), ("SCPaderborn07@sportsbots.xyz", "scp"), ("SVElversberg@sportsbots.xyz", "sve"),
    ("fcb@anonsys.net", "fcb"),
    ("Plettigoal@sportsbots.xyz", None), ("FabrizioRomano@sportsbots.xyz", None), ("cfbayern@sportsbots.xyz", None),
    ("kerry_hau@sportsbots.xyz", None), ("altobelli13@sportsbots.xyz", None), ("kicker@sportsbots.xyz", None),
    ("SkySportDE@sportsbots.xyz", None), ("SkySportNewsHD@sportsbots.xyz", None), ("iMiaSanMia@sportsbots.xyz", "fcb"),
    ("SPORT1@sportsbots.xyz", None), ("Bundesliga_DE@sportsbots.xyz", None), ("BILD_Sport@sportsbots.xyz", None),
    ("bundesliga@sportsfeed.me", None), ("bundesliga-90min_DE@flipboard.com", None),
    ("DieRotenBullen@sportsbots.xyz", "rbl"), ("RBLeipzig@sportsbots.xyz", "rbl"), ("HSV@sportsbots.xyz", "hsv"),
    ("s04@sportsbots.xyz", "s04"), ("SCPaderborn07@sportsbots.xyz", "scp"), ("SVElversberg@sportsbots.xyz", "sve"),
    ("SkySportDE@sportsbots.xyz", None), ("SPORT1@sportsbots.xyz", None), ("kerry_hau@sportsbots.xyz", None),
    ("Bayer04Fussball@sportsbots.xyz", "b04"), ("Borussia@sportsbots.xyz", "bmg"), ("werderbremen@sportsbots.xyz", "svw"),
    ("SCFreiburg@sportsbots.xyz", "scf"), ("MaxBielefeld@sportsbots.xyz", None), ("Sky_Torben@sportsbots.xyz", None),
]


def run_mastodon(index, rules, out_dir: Path) -> dict:
    from .fetchers import mastodon
    now = now_utc()
    rows = []
    for acct, club_id in MASTODON_CANDIDATES:
        try:
            items = mastodon.parse(mastodon.statuses(acct), "scan", club_id)
            rows.append({"konto": acct, "verein": club_id or "-", **score_items(items, club_id, index, rules, now)})
        except Exception as exc:
            rows.append({"konto": acct, "verein": club_id or "-", "fehler": str(exc)[:80]})
        time.sleep(0.5)
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = [f"# Mastodon-Scan {now:%d.%m.%Y %H:%M} UTC", "",
             "| Konto | Verein | Posts (seit) | 30 Tage | Meldungen | Letzter | Beispiele |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        if "fehler" in r:
            lines.append(f"| {r['konto']} | {r['verein']} | Fehler: {r['fehler']} | | | | |")
        else:
            lines.append(f"| {r['konto']} | {r['verein']} | {r['posts']} ({r['seit']}) | {r['posts_30t']} | "
                         f"{r['relevant_30t']} | {r['letzter_post']} | {'; '.join(r['beispiele'])} |")
    (out_dir / "mastodon-scan.md").write_text("\n".join(lines))
    return {r["konto"]: r.get("relevant_30t", "Fehler") for r in rows}


def score(actor: dict, club, index, rules, now) -> dict:
    handle = actor["handle"]
    try:
        data = http.get(FEED, params={"actor": handle, "limit": 100, "filter": "posts_no_replies"},
                        check_robots=False).json()
    except Exception as exc:
        return {"handle": handle, "fehler": str(exc)[:80]}
    items = parse(data, "scan", handle, club.id)
    since = now - timedelta(days=DAYS)
    recent = [it for it in items if parse_iso(it.published_at) >= since]
    examples, relevant = [], 0
    for it in recent:
        a = analyze(it.title, it.body, index, rules, club.id)
        if a.decision == "relevant" and a.findings:
            relevant += 1
            if len(examples) < 4:
                f = a.findings[0]
                name = index.players[f.player_id].name if f.player_id and f.player_id in index.players else f.club_id
                examples.append(f"{it.published_at[:10]} {name}: {f.status}")
    return {
        "handle": handle,
        "name": actor.get("displayName", ""),
        "art": kind_of(actor, club),
        "follower": actor.get("followersCount"),
        "posts_30t": len(recent),
        "relevant_30t": relevant,
        "letzter_post": max((it.published_at for it in items), default="")[:10],
        "beispiele": examples,
        "beschreibung": (actor.get("description") or "").replace("\n", " ")[:120],
    }


def run(clubs, index, rules, out_dir: Path) -> dict:
    now = now_utc()
    report: dict[str, list[dict]] = {}
    for club in clubs:
        rows = []
        for actor in candidates(club):
            rows.append(score(actor, club, index, rules, now))
            time.sleep(0.3)
        rows.sort(key=lambda r: (r.get("relevant_30t", 0), r.get("posts_30t", 0)), reverse=True)
        report[club.id] = rows
        log.info("%s: %d Kandidaten, davon mit Meldungen: %d", club.name, len(rows),
                 sum(1 for r in rows if r.get("relevant_30t")))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "bluesky-scan.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    lines = [f"# Bluesky-Scan {now:%d.%m.%Y %H:%M} UTC (letzte {DAYS} Tage)", ""]
    for club in clubs:
        lines += [f"## {club.name}", "", "| Konto | Art | Posts | Meldungen | Letzter | Beispiele |", "|---|---|---|---|---|---|"]
        for r in report[club.id]:
            if "fehler" in r:
                lines.append(f"| {r['handle']} | Fehler | | | | {r['fehler']} |")
                continue
            lines.append(f"| {r['handle']} ({r['name'][:30]}) | {r['art']} | {r['posts_30t']} | {r['relevant_30t']} | "
                         f"{r['letzter_post']} | {'; '.join(r['beispiele'])} |")
        lines.append("")
    (out_dir / "bluesky-scan.md").write_text("\n".join(lines))
    return {c: sum(1 for r in rows if r.get("relevant_30t")) for c, rows in report.items()}
