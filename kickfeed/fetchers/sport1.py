"""Sport1: Google-News-Sitemap. Liefert pro Artikel URL, Überschrift und Veröffentlichungszeit.

Wir lesen nur Überschrift + Link. Angezeigt wird beides nie, nur die eigene Faktenzeile.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from . import RawItem, http
from ..timeutil import iso, parse_iso

NS = {
    "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "news": "http://www.google.com/schemas/sitemap-news/0.9",
}


def parse(xml_text: str, source_id: str, url_filter: str = "") -> list[RawItem]:
    root = ET.fromstring(xml_text)
    items: list[RawItem] = []
    for url_el in root.findall("sm:url", NS):
        loc = (url_el.findtext("sm:loc", default="", namespaces=NS) or "").strip()
        if not loc or (url_filter and url_filter not in loc):
            continue
        title = (url_el.findtext("news:news/news:title", default="", namespaces=NS) or "").strip()
        date = (url_el.findtext("news:news/news:publication_date", default="", namespaces=NS) or "").strip()
        if not title or not date:
            continue
        items.append(RawItem(source_id, loc, loc, title, "", iso(parse_iso(date))))
    return items


def fetch(source) -> list[RawItem]:
    resp = http.get(source.raw["url"])
    return parse(resp.text, source.id, source.raw.get("url_filter", ""))
