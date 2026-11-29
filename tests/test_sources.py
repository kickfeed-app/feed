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
