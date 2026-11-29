"""Kurzangaben einer Artikelseite: Titel, Kurzbeschreibung, Veröffentlichungszeit.

Gelesen werden nur die Meta-Angaben, die eine Seite selbst für Vorschauen bereitstellt
(OpenGraph, Beschreibung, JSON-LD). Der Artikeltext wird nicht gespeichert.
Angezeigt wird davon nie etwas, es dient nur der Auswertung.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser

from . import http
from ..timeutil import iso, parse_iso

POLITE_DELAY = 1.0          # Sekunden zwischen zwei Artikelabrufen


@dataclass
class ArticleMeta:
    title: str = ""
    description: str = ""
    published: str = ""     # ISO-Zeit oder leer


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.jsonld: list[str] = []
        self.times: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self.title = ""

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if key and "content" in a and key not in self.meta:
                self.meta[key] = a["content"]
        elif tag == "title":
            self._in_title = True
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in_jsonld = True
            self.jsonld.append("")
        elif tag == "time" and a.get("datetime"):
            self.times.append(a["datetime"])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            self._in_jsonld = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._in_jsonld:
            self.jsonld[-1] += data


def _jsonld_date(blocks: list[str]) -> str:
    for raw in blocks:
        for m in re.finditer(r'"datePublished"\s*:\s*"([^"]+)"', raw):
            return m.group(1)
        try:
            json.loads(raw)
        except ValueError:
            continue
    return ""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(text or "")).strip()


def parse(html_text: str) -> ArticleMeta:
    p = _MetaParser()
    try:
        p.feed(html_text)
    except Exception:          # kaputtes HTML: nehmen, was bis dahin gelesen wurde
        pass
    m = p.meta
    title = m.get("og:title") or m.get("twitter:title") or p.title
    desc = m.get("og:description") or m.get("description") or m.get("twitter:description") or ""
    published = (m.get("article:published_time") or m.get("og:article:published_time")
                 or m.get("datepublished") or _jsonld_date(p.jsonld) or (p.times[0] if p.times else ""))
    pub_iso = ""
    if published:
        try:
            pub_iso = iso(parse_iso(published))
        except (ValueError, TypeError):
            pub_iso = ""
    return ArticleMeta(_clean(title), _clean(desc), pub_iso)


def fetch(url: str) -> ArticleMeta:
    time.sleep(POLITE_DELAY)
    resp = http.get(url)
    return parse(resp.text)
