"""Vereinswebsites: Artikel-Metadaten, Sitemaps, nur neue Adressen abrufen, Details für Sport1/Bayern."""

from datetime import timedelta

import pytest

from kickfeed import config, db
from kickfeed.fetchers import RawItem, article, club_sitemap
from kickfeed.pipeline import add_details, collect_club_sitemap

from .conftest import NOW, hours_ago

ARTICLE = """<!doctype html><html><head>
<title>Muheim fällt aus | HSV</title>
<meta property="og:title" content="Miro Muheim fällt vorerst aus">
<meta property="og:description" content="Der HSV muss wegen einer Muskelverletzung zwei Wochen auf Miro Muheim verzichten.">
<meta property="article:published_time" content="2026-11-23T16:20:00+01:00">
</head><body><p>Langer Artikeltext ...</p></body></html>"""

ARTICLE_JSONLD = """<html><head><meta name="description" content="Kurz &amp; knapp.">
<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-11-28T10:00:00Z"}</script>
<title>Titel aus dem Title-Tag</title></head></html>"""

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
 <url><loc>https://www.hsv.de/news/a</loc></url>
 <url><loc>https://www.hsv.de/news/b</loc></url>
 <url><loc>https://www.hsv.de/tickets</loc></url>
</urlset>"""

INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
 <sitemap><loc>https://example.org/sitemap0.xml</loc><lastmod>2026-11-29</lastmod></sitemap>
</sitemapindex>"""


def test_article_meta_from_opengraph():
    m = article.parse(ARTICLE)
    assert m.title == "Miro Muheim fällt vorerst aus"
    assert "Muskelverletzung" in m.description
    assert m.published == "2026-11-23T15:20:00Z"


def test_article_meta_fallbacks():
    m = article.parse(ARTICLE_JSONLD)
    assert m.title == "Titel aus dem Title-Tag"
    assert m.description == "Kurz & knapp."
    assert m.published == "2026-11-28T10:00:00Z"


def test_parse_sitemap_and_index():
    children, urls = club_sitemap.parse_sitemap(SITEMAP.encode())
    assert children == [] and len(urls) == 3
    children, urls = club_sitemap.parse_sitemap(INDEX.encode())
    assert children == ["https://example.org/sitemap0.xml"] and urls == []


class FakeResp:
    def __init__(self, text):
        self.text = text
        self.content = text.encode()


def hsv_source():
    return next(s for s in config.load_sources() if s.id == "web_hsv")


def test_list_urls_filters_pattern(monkeypatch):
    monkeypatch.setattr(club_sitemap.http, "get", lambda url, **kw: FakeResp(SITEMAP))
    assert club_sitemap.list_urls(hsv_source()) == ["https://www.hsv.de/news/a", "https://www.hsv.de/news/b"]


def test_first_run_only_remembers_then_fetches_new(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "c.db")
    src = hsv_source()
    urls = ["https://www.hsv.de/news/a", "https://www.hsv.de/news/b"]
    monkeypatch.setattr(club_sitemap, "list_urls", lambda s: list(urls))
    fetched = []

    def fake_fetch(u):
        fetched.append(u)
        return article.ArticleMeta("Miro Muheim fällt vorerst aus", "Muskelverletzung", hours_ago(1))

    monkeypatch.setattr(article, "fetch", fake_fetch)
    assert collect_club_sitemap(conn, src, NOW) == []          # erster Lauf: nur merken
    assert fetched == []
    urls.append("https://www.hsv.de/news/c")
    items = collect_club_sitemap(conn, src, NOW + timedelta(minutes=30))
    assert fetched == ["https://www.hsv.de/news/c"]
    assert len(items) == 1 and items[0].club_hint == "hsv" and items[0].body == "Muskelverletzung"
    assert collect_club_sitemap(conn, src, NOW + timedelta(hours=1)) == []   # schon bekannt


def test_empty_sitemap_is_an_error(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "c.db")
    monkeypatch.setattr(club_sitemap, "list_urls", lambda s: [])
    with pytest.raises(RuntimeError):
        collect_club_sitemap(conn, hsv_source(), NOW)


def test_details_only_for_new_items(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "c.db")
    src = next(s for s in config.load_sources() if s.id == "sport1")
    old = RawItem("sport1", "u1", "https://www.sport1.de/u1", "Alt", "", hours_ago(2))
    conn.execute("INSERT INTO raw_items(source_id, external_id, url, title, body, published_at, fetched_at) "
                 "VALUES('sport1','u1','https://www.sport1.de/u1','Alt','',?,?)", (hours_ago(2), hours_ago(2)))
    new = RawItem("sport1", "u2", "https://www.sport1.de/u2", "Neu", "", hours_ago(1))
    calls = []
    monkeypatch.setattr(article, "fetch", lambda u: calls.append(u) or article.ArticleMeta("t", "Zerrung", ""))
    assert add_details(conn, src, [old, new], NOW, 7) == 1
    assert calls == ["https://www.sport1.de/u2"] and new.body == "Zerrung" and old.body == ""


RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>SVE</title>
<item><title>Max Muster f&#228;llt mit Zerrung aus</title><link>https://sv07elversberg.de/a/</link>
<pubDate>Sun, 29 Nov 2026 08:24:00 +0000</pubDate><guid>https://sv07elversberg.de/?p=1</guid>
<description><![CDATA[<p>Der Stürmer fehlt zwei Wochen. [&#8230;]</p>]]></description></item>
</channel></rss>""".encode("utf-8")


def test_rss_parse():
    from kickfeed.fetchers import rss
    items = rss.parse(RSS, "rss_elversberg", "sve")
    assert len(items) == 1
    it = items[0]
    assert it.title == "Max Muster fällt mit Zerrung aus" and it.url == "https://sv07elversberg.de/a/"
    assert it.body == "Der Stürmer fehlt zwei Wochen." and it.published_at == "2026-11-29T08:24:00Z"
    assert it.club_hint == "sve"


def test_gzip_sitemap():
    import gzip
    children, urls = club_sitemap.parse_sitemap(gzip.compress(SITEMAP.encode()))
    assert len(urls) == 3


def test_links_from_listing_pages_incl_json():
    page = ('<a href="/de/de/aktuelles/news/news.html/2026/11/29/Brandt-faellt-aus.html">x</a>'
            '{"link":"https:\\/\\/www.bvb.de\\/de\\/de\\/aktuelles\\/news\\/news.html\\/2026\\/11\\/28\\/Kader.html"}'
            '<a href="/de/de/tickets.html">t</a>')
    src = next(s for s in config.load_sources() if s.id == "web_bvb")
    urls = club_sitemap.links_from_pages([("https://www.bvb.de/de/de/aktuelles/news.html", page)],
                                         src.raw["link_pattern"])
    assert urls == ["https://www.bvb.de/de/de/aktuelles/news/news.html/2026/11/29/Brandt-faellt-aus.html",
                    "https://www.bvb.de/de/de/aktuelles/news/news.html/2026/11/28/Kader.html"]
