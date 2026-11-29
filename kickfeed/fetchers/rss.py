"""RSS- und Atom-Feeds (z. B. WordPress-Seiten wie SV Elversberg).

Pro Eintrag: Titel, Link, Datum und Kurztext (HTML wird entfernt). Angezeigt wird davon nie
etwas, es dient nur der Auswertung.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET

from . import RawItem, http
from ..timeutil import iso, now_utc, parse_iso

ATOM = "{http://www.w3.org/2005/Atom}"
_TAGS = re.compile(r"<[^>]+>")


def _text(el, *names) -> str:
    for n in names:
        found = el.find(n)
        if found is not None and (found.text or "").strip():
            return found.text.strip()
    return ""


def _plain(raw: str) -> str:
    text = _TAGS.sub(" ", html.unescape(raw or ""))
    text = re.sub(r"\[(…|\.\.\.)\]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def parse(xml_bytes: bytes, source_id: str, club_id: str | None = None) -> list[RawItem]:
    root = ET.fromstring(xml_bytes)
    items: list[RawItem] = []
    entries = root.findall("./channel/item") or root.findall(f"{ATOM}entry")
    for e in entries:
        title = _plain(_text(e, "title", f"{ATOM}title"))
        link = _text(e, "link")
        if not link:
            link_el = e.find(f"{ATOM}link")
            link = link_el.get("href", "") if link_el is not None else ""
        date = _text(e, "pubDate", f"{ATOM}published", f"{ATOM}updated")
        desc = _plain(_text(e, "description", f"{ATOM}summary"))
        if not title or not link:
            continue
        try:
            published = iso(parse_iso(date)) if date else iso(now_utc())
        except (ValueError, TypeError):
            published = iso(now_utc())
        guid = _text(e, "guid", f"{ATOM}id") or link
        items.append(RawItem(source_id, guid, link, title, desc, published, club_id))
    return items


def fetch(source) -> list[RawItem]:
    resp = http.get(source.raw["url"])
    return parse(resp.content, source.id, source.raw.get("club"))
