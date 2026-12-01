from kickfeed.fetchers import mastodon


def test_parse_statuses():
    data = [
        {"id": "1", "uri": "https://sportsbots.xyz/users/Plettigoal/statuses/1", "url": "https://sportsbots.xyz/@Plettigoal/1",
         "created_at": "2026-12-01T10:00:00.000Z", "content": "<p>🚨 Tom Keller fällt aus.<br>Muskelfaserriss.</p>",
         "reblog": None, "in_reply_to_id": None, "media_attachments": [{"description": "Grafik"}]},
        {"id": "2", "uri": "u2", "url": "u2", "created_at": "2026-12-01T10:00:00Z", "content": "<p>x</p>",
         "reblog": {"id": "9"}, "in_reply_to_id": None},
        {"id": "3", "uri": "u3", "url": "u3", "created_at": "2026-12-01T10:00:00Z", "content": "<p>Antwort</p>",
         "reblog": None, "in_reply_to_id": "1"},
    ]
    items = mastodon.parse(data, "m", "fcb")
    assert len(items) == 1
    it = items[0]
    assert it.title == "🚨 Tom Keller fällt aus." and "Muskelfaserriss." in it.body and "[Bildbeschreibung] Grafik" in it.body
    assert it.url == "https://sportsbots.xyz/@Plettigoal/1" and it.club_hint == "fcb"
