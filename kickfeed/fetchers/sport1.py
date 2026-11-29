"""Google-News-Sitemaps (Sport1, FC Bayern). Liefern pro Artikel URL, Überschrift und Zeit.

Mit `details: true` in sources.yaml wird für neue Artikel zusätzlich die Kurzbeschreibung
der Artikelseite gelesen (fetchers/article.py). Angezeigt wird davon nie etwas.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from . import RawItem, http
from ..timeutil import iso, parse_iso

NS = {
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "news": "http://www.google.com/schemas/sitemap-news/0.9",
}


MIRROR_HOSTS = ("https://wp.sport1.de/", "http://wp.sport1.de/")


def normalize_url(url: str) -> str:
    for host in MIRROR_HOSTS:
        if url.startswith(host):
            return "https://www.sport1.de/" + url[len(host):]
    return url


def parse(xml_text: str, source_id: str, url_filter: str = "", club_id: str | None = None) -> list[RawItem]:
    root = ET.fromstring(xml_text)
    items: list[RawItem] = []
    seen: set[str] = set()
    for url_el in root.findall("sm:url", NS):
        loc = (url_el.findtext("sm:loc", default="", namespaces=NS) or "").strip()
        if not loc or (url_filter and url_filter not in loc):
            continue
        loc = normalize_url(loc)              # Sport1 listet Artikel auch unter wp.sport1.de
        if loc in seen:
            continue
        seen.add(loc)
        title = (url_el.findtext("news:news/news:title", default="", namespaces=NS) or "").strip()
        date = (url_el.findtext("news:news/news:publication_date", default="", namespaces=NS) or "").strip()
        if not title or not date:
            continue
        items.append(RawItem(source_id, loc, loc, title, "", iso(parse_iso(date)), club_id))
    return items


def child_sitemaps(xml_text: str) -> list[str]:
    """Bei einer Index-Datei (sitemapindex) die Adressen der Unter-Sitemaps, sonst []."""
    root = ET.fromstring(xml_text)
    if not root.tag.endswith("sitemapindex"):
        return []
    return [(el.findtext("sm:loc", default="", namespaces=NS) or "").strip() for el in root.findall("sm:sitemap", NS)]


def fetch(source) -> list[RawItem]:
    timeout = float(source.raw.get("timeout", http.TIMEOUT))
    resp = http.get(source.raw["url"], timeout=timeout)
    text = resp.text
    children = [c for c in child_sitemaps(text) if c]
    if children:                               # z. B. RNZ: Index mit einer aktuellen News-Sitemap
        text = http.get(children[0], timeout=timeout).text
    return parse(text, source.id, source.raw.get("url_filter", ""), source.raw.get("club"))
