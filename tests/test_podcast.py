"""Podcast-Quelle: Feed lesen, Abschnitte bilden, nur neue Folgen, Limit."""

from datetime import datetime, timezone

from kickfeed import config, db
from kickfeed.fetchers import podcast

FEED = b"""<?xml version="1.0"?><rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<item><title>Folge 2</title><guid>g2</guid><pubDate>Thu, 03 Dec 2026 16:00:00 +0100</pubDate>
<enclosure url="https://cdn.example/2.mp3" type="audio/mpeg"/></item>
<item><title>Folge 1</title><guid>g1</guid><pubDate>Thu, 12 Nov 2026 16:00:00 +0100</pubDate>
<enclosure url="https://cdn.example/1.mp3" type="audio/mpeg"/></item>
<item><title>ohne Audio</title><guid>g0</guid><pubDate>Thu, 12 Nov 2026 16:00:00 +0100</pubDate></item>
</channel></rss>"""
NOW = datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc)


def test_parse_feed():
    eps = podcast.parse_feed(FEED)
    assert [e["guid"] for e in eps] == ["g2", "g1"]
    assert eps[0]["published"].startswith("2026-12-03T15:00")


def test_windows_carry_previous_sentence():
    segs = [{"start": i * 30, "text": f"Satz {i} " + "x" * 200} for i in range(8)]
    parts = podcast.windows(segs, chars=500)
    assert parts[0][0] == 0 and len(parts) >= 3
    assert parts[1][1].startswith("Satz 2") and "Satz 3" in parts[1][1]   # letzter Satz davor vorangestellt


def test_collect_only_new_and_recent(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "k.db")
    src = config.Source(id="pod_x", name="Testpodcast", type="podcast", status="erlaubt",
                        raw={"url": "https://feed.example/rss", "vertrauen": "niedrig"})

    class Resp:
        content = FEED
    monkeypatch.setattr(podcast.http, "get", lambda url, **kw: Resp())
    calls = []
    monkeypatch.setattr(podcast, "transcribe_episode",
                        lambda url, key: calls.append(url) or [{"start": 65, "text": "Musiala trainiert wieder voll mit."}])
    items = podcast.collect(conn, src, NOW, key="k")
    assert calls == ["https://cdn.example/2.mp3"] and len(items) == 1
    assert items[0].title == "Testpodcast: Folge 2 (ab Min. 1)" and items[0].external_id == "g2#000"
    assert podcast.collect(conn, src, NOW, key="k") == []          # Folge 2 fertig, Folge 1 zu alt
    assert calls == ["https://cdn.example/2.mp3"]
    st = dict(conn.execute("SELECT guid, status FROM podcast_episodes").fetchall())
    assert st == {"g2": "fertig", "g1": "zu_alt"}


def test_rate_limit_retries_later(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "k.db")
    src = config.Source(id="pod_x", name="T", type="podcast", status="erlaubt", raw={"url": "u"})

    class Resp:
        content = FEED
    monkeypatch.setattr(podcast.http, "get", lambda url, **kw: Resp())

    def limited(url, key):
        raise podcast.RateLimited("60")
    monkeypatch.setattr(podcast, "transcribe_episode", limited)
    assert podcast.collect(conn, src, NOW, key="k") == []
    assert conn.execute("SELECT COUNT(*) FROM podcast_episodes WHERE guid='g2'").fetchone()[0] == 0


def test_podcast_sources_low_trust_non_commercial():
    pods = [s for s in config.load_sources() if s.type == "podcast"]
    assert {s.id for s in pods} == {"pod_gamechanger", "pod_fernschuss"}
    assert all(s.low_trust and not s.commercial_ok for s in pods)
