"""Bluesky: öffentliche Posts offizieller Vereinsaccounts über die offene API (ohne Anmeldung).

Reposts werden übersprungen (das sind Inhalte anderer Accounts).
"""

from __future__ import annotations

from . import RawItem, http
from ..timeutil import iso, parse_iso

API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"


def parse(data: dict, source_id: str, handle: str, club_id: str | None) -> list[RawItem]:
    items: list[RawItem] = []
    for entry in data.get("feed", []):
        if entry.get("reason"):                      # Repost
            continue
        post = entry.get("post") or {}
        author = (post.get("author") or {}).get("handle", "")
        if author and author != handle:
            continue
        record = post.get("record") or {}
        text = (record.get("text") or "").strip()
        uri = post.get("uri", "")
        created = record.get("createdAt") or post.get("indexedAt")
        if not text or not uri or not created:
            continue
        rkey = uri.rsplit("/", 1)[-1]
        url = f"https://bsky.app/profile/{handle}/post/{rkey}"
        first_line = text.splitlines()[0]
        items.append(RawItem(source_id, uri, url, first_line, text, iso(parse_iso(created)), club_id))
    return items


def fetch(source) -> list[RawItem]:
    handle = source.raw["handle"]
    resp = http.get(API, params={"actor": handle, "limit": 50, "filter": "posts_no_replies"}, check_robots=False)
    return parse(resp.json(), source.id, handle, source.raw.get("club"))
