"""Vereinswebsites über ihre Sitemap.

Die meisten Vereins-Sitemaps haben kein Datum pro Artikel. Deshalb:
- Beim ersten Lauf werden alle vorhandenen Artikel-Adressen nur als "bekannt" gemerkt.
- Danach werden nur Adressen abgerufen, die NEU in der Sitemap auftauchen (höchstens
  `max_new_per_run` pro Lauf), und von diesen nur Titel und Kurzbeschreibung gelesen.
So bleiben die Abrufe selten und alte Artikel kommen nicht in den Feed.
"""

from __future__ import annotations

import gzip
import re
import xml.etree.ElementTree as ET

from . import http

NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
MAX_CHILD_SITEMAPS = 5


def parse_sitemap(xml_text: str) -> tuple[list[str], list[str]]:
    """(Unter-Sitemaps, Seiten-Adressen). Versteht auch gzip-komprimierte Sitemaps."""
    data = xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    root = ET.fromstring(data)
    tag = root.tag.rsplit("}", 1)[-1]
    locs = [(el.text or "").strip() for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "loc"]
    locs = [l for l in locs if l]
    if tag == "sitemapindex":
        return locs, []
    return [], locs


def list_urls(source) -> list[str]:
    """Alle Artikel-Adressen aus der Sitemap, die zum Muster der Quelle passen."""
    raw = source.raw
    pattern = re.compile(raw["url_pattern"])
    child_filter = re.compile(raw["child_pattern"]) if raw.get("child_pattern") else None
    resp = http.get(raw["sitemap"])
    children, urls = parse_sitemap(resp.content)
    if children:
        if child_filter:
            children = [c for c in children if child_filter.search(c)]
        for child in children[:MAX_CHILD_SITEMAPS]:
            _, more = parse_sitemap(http.get(child).content)
            urls.extend(more)
    seen, out = set(), []
    for u in urls:
        if pattern.search(u) and u not in seen:
            seen.add(u)
            out.append(u)
    return out
