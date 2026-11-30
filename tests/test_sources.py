"""Parser der Quellen mit gespeicherten Beispielantworten (ohne Netzwerk)."""

from kickfeed import config
from kickfeed.fetchers import bluesky, openligadb, sport1, wikipedia

SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"
        xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
  <url>
    <loc>https://www.sport1.de/news/fussball/bundesliga/2026/11/beispiel-eins</loc>
    <news:news>
      <news:publication><news:name>SPORT1</news:name><news:language>de</news:language></news:publication>
      <news:publication_date>2026-11-29T10:02:26.000Z</news:publication_date>
      <news:title><![CDATA[Beispielverein: Spieler muss operiert werden]]></news:title>
    </news:news>
    <image:image><image:loc>https://example.org/bild.jpg</image:loc></image:image>
  </url>
  <url>
    <loc>https://www.sport1.de/news/tennis/2026/11/anderes-thema</loc>
    <news:news>
      <news:publication_date>2026-11-29T09:00:00.000Z</news:publication_date>
      <news:title><![CDATA[Tennis-Thema]]></news:title>
    </news:news>
  </url>
</urlset>"""


def test_sport1_sitemap_parse_and_filter():
    items = sport1.parse(SITEMAP, "sport1", "/fussball/bundesliga/")
    assert len(items) == 1
    it = items[0]
    assert it.title == "Beispielverein: Spieler muss operiert werden"
    assert it.published_at == "2026-11-29T10:02:26Z"
    assert it.url.endswith("beispiel-eins")


def test_bluesky_parse_skips_reposts_and_others():
    data = {
        "feed": [
            {"post": {"uri": "at://did:plc:x/app.bsky.feed.post/abc123", "author": {"handle": "werder.de"},
                      "record": {"text": "Lukas Brandt ist zurück im Kader!\nMehr dazu bald.", "createdAt": "2026-11-29T09:00:00.000Z"}}},
            {"post": {"uri": "at://did:plc:y/app.bsky.feed.post/zzz", "author": {"handle": "jemand.bsky.social"},
                      "record": {"text": "Repost", "createdAt": "2026-11-29T08:00:00Z"}},
             "reason": {"$type": "app.bsky.feed.defs#reasonRepost"}},
        ]
    }
    items = bluesky.parse(data, "bsky_werder", "werder.de", "svw")
    assert len(items) == 1
    assert items[0].url == "https://bsky.app/profile/werder.de/post/abc123"
    assert items[0].title == "Lukas Brandt ist zurück im Kader!"
    assert items[0].club_hint == "svw"


def test_openligadb_parse_and_club_mapping():
    data = [{"matchID": 1, "matchDateTimeUTC": "2026-12-05T14:30:00Z", "matchIsFinished": False,
             "team1": {"teamName": "SV Werder Bremen"}, "team2": {"teamName": "FC Bayern München"}}]
    fx = openligadb.parse(data, "Bundesliga")
    assert fx[0].kickoff_utc == "2026-12-05T14:30:00Z"
    clubs = config.load_clubs()
    assert openligadb.match_club(fx[0].home_name, clubs) == "svw"
    assert openligadb.match_club(fx[0].away_name, clubs) == "fcb"
    assert openligadb.match_club("SV 07 Elversberg", clubs) == "sve"


def test_wikipedia_squad_skips_loans():
    text = """
== Players ==
=== Current squad ===
{{Fs start}}
{{Fs player|no=1|nat=GER|pos=GK|name=[[Max Muster]]}}
{{Fs player|no=5|nat=NED|pos=DF|name=[[Jan van Beispiel (footballer)|Jan van Beispiel]]}}
{{Fs end}}
=== Out on loan ===
{{Fs start}}
{{Fs player|no=—|nat=GER|pos=FW|name=[[Leih Spieler]]}}
{{Fs end}}
== History ==
"""
    assert wikipedia.parse_squad(text) == ["Max Muster", "Jan van Beispiel"]


def test_wikipedia_squad_includes_other_players_under_contract():
    text = """
=== Current squad ===
{{Fs player|no=1|nat=GER|pos=GK|name=[[Max Muster]]}}
=== Other players under contract ===
{{Fs player|no=—|nat=CRO|pos=DF|name=[[Mario Vušković]] (doping ban)}}
=== Out on loan ===
{{Fs player|no=—|nat=GER|pos=FW|name=[[Leih Spieler]]}}
"""
    assert wikipedia.parse_squad(text) == ["Max Muster", "Mario Vušković"]


def test_sport1_mirror_urls_are_merged():
    from kickfeed.fetchers import sport1
    xml = """<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
 <url><loc>https://www.sport1.de/news/fussball/bundesliga/2026/11/a</loc>
  <news:news><news:title>A</news:title><news:publication_date>2026-11-28T10:00:00+01:00</news:publication_date></news:news></url>
 <url><loc>https://wp.sport1.de/news/fussball/bundesliga/2026/11/a</loc>
  <news:news><news:title>A</news:title><news:publication_date>2026-11-28T10:00:00+01:00</news:publication_date></news:news></url>
</urlset>"""
    items = sport1.parse(xml, "sport1", "/fussball/bundesliga/")
    assert [i.url for i in items] == ["https://www.sport1.de/news/fussball/bundesliga/2026/11/a"]


def test_reset_merges_sport1_mirror_items(tmp_path):
    from kickfeed import db
    from kickfeed.pipeline import reset_processing
    c = db.connect(tmp_path / "m.db")
    for host in ("https://www.sport1.de/", "https://wp.sport1.de/"):
        u = host + "x"
        c.execute("INSERT INTO raw_items(source_id, external_id, url, title, body, published_at, fetched_at) "
                  "VALUES('sport1', ?, ?, 't', '', '2026-11-28T10:00:00Z', '2026-11-28T10:00:00Z')", (u, u))
    c.execute("INSERT INTO raw_items(source_id, external_id, url, title, body, published_at, fetched_at) "
              "VALUES('sport1', 'https://wp.sport1.de/y', 'https://wp.sport1.de/y', 't', '', "
              "'2026-11-28T10:00:00Z', '2026-11-28T10:00:00Z')")
    reset_processing(c)
    urls = sorted(r[0] for r in c.execute("SELECT url FROM raw_items"))
    assert urls == ["https://www.sport1.de/x", "https://www.sport1.de/y"]


def test_news_sitemap_index_children():
    from kickfeed.fetchers import sport1
    idx = """<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>https://www.rnz.de/sitemap/43-2026-4-0001.xml</loc></sitemap></sitemapindex>"""
    assert sport1.child_sitemaps(idx) == ["https://www.rnz.de/sitemap/43-2026-4-0001.xml"]
    assert sport1.child_sitemaps('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>') == []


def test_min_interval_per_source(tmp_path):
    from datetime import timedelta
    from kickfeed import config, db
    from kickfeed.pipeline import _health, _too_soon
    from .conftest import NOW
    conn = db.connect(tmp_path / "i.db")
    srcs = {s.id: s for s in config.load_sources()}
    _health(conn, "sport1", NOW, True)
    _health(conn, "web_hsv", NOW, True)
    later = NOW + timedelta(minutes=12)
    assert not _too_soon(conn, srcs["sport1"], later)       # Sport1: alle 10 Minuten
    assert _too_soon(conn, srcs["web_hsv"], later)           # Vereinsseiten: alle 25 Minuten
    assert not _too_soon(conn, srcs["web_hsv"], NOW + timedelta(minutes=25))
