"""Quellen-Check: prüft Kandidaten-Websites so, wie der Feed sie später abrufen würde.

Läuft auf den GitHub-Servern (Workflow "Bluesky-/Mastodon-Konten suchen", was = quellencheck), weil
manche Seiten dort anders antworten als im Browser. Pro Kandidat:
- robots.txt: darf unser Bot? Gibt es einen Vorbehalt gegen Text- und Data-Mining (TDM)?
- Startseite/Adresse: erreichbar? Verweist sie auf einen RSS-Feed (automatische Erkennung)?
- Feed: wie viele Einträge, wie aktuell, wie viele davon brauchbare Spielermeldungen (eigene Auswertung)?
Ausgegeben werden nur Zahlen, Datum, Spielername und Status, keine Überschriften oder Texte.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .bskyscan import score_items
from .fetchers import http, rss
from .fetchers.club_sitemap import parse_sitemap
from .timeutil import now_utc

log = logging.getLogger(__name__)

# (Adresse, Verein). Startseiten werden nach RSS-Feeds durchsucht, Feeds direkt ausgewertet.
CANDIDATES = [
    # Runde 4 (02.12.)
    ("https://schalke04.de/category/alle_news/", "s04"),
    ("https://schalke04.de/aktuelles/newscenter/", "s04"),
]
CANDIDATES_RUNDE3 = [
    ("https://schalke04.de/category/alle_news/feed/", "s04"),
    ("https://schalke04.de/aktuelles/feed/", "s04"),
    ("https://schalke04.de/category/profis/feed/", "s04"),
    ("https://www.scp07.de/Aktuelles/", "scp"),
    ("https://www.scp07.de/Teams/Profis/News-Profis/", "scp"),
]
CANDIDATES_RUNDE2 = [
    ("https://www.scp07.de/Newsarchiv/", "scp"),
    ("https://www.scp07.de/Impressum/", "scp"),
    ("https://schalke04.de/news/", "s04"),
    ("https://schalke04.de/category/alle_news/", "s04"),
    ("https://schalke04.de/impressum/", "s04"),
    ("https://schalke04.de/nutzungsbedingungen/", "s04"),
    ("https://www.waz.de/nutzungsbedingungen/", "s04"),
    ("https://www.waz.de/impressum/", "s04"),
]
CANDIDATES_RUNDE1 = [
    # Schalke
    ("https://schalke04.de/", "s04"),
    ("https://schalke04.de/feed/", "s04"),
    ("https://schalke04.de/news/feed/", "s04"),
    ("https://schalke04.de/sitemap_index.xml", "s04"),
    ("https://www.reviersport.de/", "s04"),
    ("https://www.waz.de/sport/fussball/s04/", "s04"),
    ("https://www.ruhrnachrichten.de/sport/fc-schalke-04/", "s04"),
    ("https://www.schalke-unser.de/", "s04"),
    ("https://www.90min.de/teams/schalke", "s04"),
    # Paderborn
    ("https://www.scp07.de/", "scp"),
    ("https://www.scp07.de/rss", "scp"),
    ("https://www.scp07.de/feed/", "scp"),
    ("https://www.scp07.de/sitemap.xml", "scp"),
    ("https://www.westfalen-blatt.de/", "scp"),
    ("https://www.radiohochstift.de/", "scp"),
    ("https://www.90min.de/teams/sc-paderborn-07", "scp"),
]

TDM_HINT = re.compile(r"tdm-reservation|text[- ]?(und|and|&)[- ]?data[- ]?mining|data[- ]?mining|\btdm\b", re.I)
RSS_LINK = re.compile(r"<link[^>]+type=[\"']application/(rss|atom)\+xml[\"'][^>]*>", re.I)
NEWSY = re.compile(r"news|archiv|artikel|aktuell|meldung|profis", re.I)
HREF = re.compile(r"href=[\"']([^\"']+)[\"']", re.I)


def _robots(host: str) -> dict:
    out = {"robots": "fehlt", "tdm": ""}
    try:
        resp = http._session.get(f"{host}/robots.txt", timeout=http.TIMEOUT)
        if resp.status_code < 400:
            out["robots"] = "ok"
            if TDM_HINT.search(resp.text):
                out["tdm"] = "Vorbehalt in robots.txt"
        else:
            out["robots"] = f"HTTP {resp.status_code}"
    except Exception as exc:                       # noqa: BLE001
        out["robots"] = f"Fehler {type(exc).__name__}"
    try:
        resp = http._session.get(f"{host}/.well-known/tdmrep.json", timeout=http.TIMEOUT)
        if resp.status_code == 200 and resp.text.strip().startswith(("[", "{")):
            out["tdm"] = (out["tdm"] + "; " if out["tdm"] else "") + "tdmrep.json vorhanden"
    except Exception:                              # noqa: BLE001
        pass
    return out


def _kind(content: bytes, ctype: str) -> str:
    head = content[:600].lstrip().lower()
    if head[:2] == b"\x1f\x8b" or b"<urlset" in head or b"<sitemapindex" in head:
        return "sitemap"
    if b"<rss" in head or b"<feed" in head or "rss" in ctype or "atom" in ctype:
        return "feed"
    return "html"


def check(url: str, club_id: str, index, rules, now) -> dict:
    parts = urlparse(url)
    host = f"{parts.scheme}://{parts.netloc}"
    row = {"adresse": url, "verein": club_id, **_robots(host)}
    try:
        http.get(url, retries=0)                   # prüft robots.txt für unseren Bot
    except http.Blocked:
        row["ergebnis"] = "robots.txt verbietet unseren Bot"
        return row
    except Exception as exc:                       # noqa: BLE001
        row["ergebnis"] = f"nicht erreichbar ({str(exc)[:80]})"
        return row
    resp = http._session.get(url, timeout=http.TIMEOUT)
    kind = _kind(resp.content, resp.headers.get("content-type", ""))
    row["art"] = kind
    if kind == "feed":
        try:
            items = rss.parse(resp.content, "check", club_id)
        except Exception as exc:                   # noqa: BLE001
            row["ergebnis"] = f"Feed nicht lesbar ({exc})"
            return row
        row.update(score_items(items, club_id, index, rules, now))
        row["ergebnis"] = "Feed"
    elif kind == "sitemap":
        try:
            children, locs = parse_sitemap(resp.content)
            row["ergebnis"] = f"Sitemap: {len(children)} Unter-Sitemaps, {len(locs)} Seiten"
            row["beispiel_pfade"] = [urlparse(u).path for u in (children or locs)[:5]]
        except Exception as exc:                   # noqa: BLE001
            row["ergebnis"] = f"Sitemap nicht lesbar ({exc})"
    else:
        text = re.sub(r"<[^>]+>", " ", resp.text)
        hits = [re.sub(r"\s+", " ", text[max(0, m.start() - 70):m.end() + 70]) for m in TDM_HINT.finditer(text)]
        if hits:
            row["tdm"] = (row["tdm"] + "; " if row["tdm"] else "") + "Hinweis im Text: " + " | ".join(hits[:3])
        own = re.compile(r"href=[\"']((?:https?://" + re.escape(parts.netloc) + r")?/[^\"'#?]+)", re.I)
        paths = []
        for m in own.finditer(resp.text):
            path = urlparse(urljoin(url, m.group(1))).path
            if NEWSY.search(path) and path not in paths:
                paths.append(path)
        two = []
        for m in own.finditer(resp.text):
            path = urlparse(urljoin(url, m.group(1))).path
            if len([x for x in path.split("/") if x]) == 2 and path not in two:
                two.append(path)
        row["pfade_2_ebenen"] = two[:25]
        row["news_links"] = paths[:12]
        row["news_links_anzahl"] = len(paths)
        feeds = []
        for tag in RSS_LINK.finditer(resp.text):
            m = HREF.search(tag.group(0))
            if m:
                feeds.append(urljoin(url, m.group(1)))
        row["ergebnis"] = f"Seite erreichbar ({len(resp.content)//1024} KB)"
        row["feeds_gefunden"] = feeds[:6]
    return row


def run(index, rules, out_dir: Path, candidates=None) -> dict:
    now = now_utc()
    rows, seen = [], set()
    queue = list(candidates or CANDIDATES)
    while queue:
        url, club = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        log.info("prüfe %s", url)
        row = check(url, club, index, rules, now)
        rows.append(row)
        for f in row.get("feeds_gefunden", []):    # gefundene Feeds gleich mitprüfen
            if f not in seen and "comments" not in f:
                queue.append((f, club))
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# Quellen-Check", ""]
    for r in rows:
        lines.append(f"## {r['adresse']} ({r['verein']})")
        for k, v in r.items():
            if k not in ("adresse", "verein") and v not in ("", [], None):
                lines.append(f"- {k}: {v}")
        lines.append("")
    (out_dir / "quellencheck.md").write_text("\n".join(lines), encoding="utf-8")
    return {r["adresse"]: r.get("relevant_30t", r.get("ergebnis")) for r in rows}
