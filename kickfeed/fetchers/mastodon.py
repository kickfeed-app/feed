"""Mastodon / Fediverse: öffentliche Posts eines Kontos über die offene Mastodon-API (ohne Anmeldung).

Gelesen wird über einen großen Server (Standard mastodon.social), der das Konto kennt.
Genutzt u. a. für Spiegel-Bots (z. B. sportsbots.xyz: Plettenberg, Romano, Vereinskonten von X).
Reposts und Antworten werden übersprungen.
"""

from __future__ import annotations

import html
import re

from . import RawItem, http
from .bluesky import ALT_MARK
from ..timeutil import iso, parse_iso

DEFAULT_API = "https://mastodon.social"
_BR = re.compile(r"<br\s*/?>|</p>\s*<p[^>]*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]+>")


def html_to_text(raw: str) -> str:
    text = _BR.sub("\n", raw or "")
    text = html.unescape(_TAGS.sub("", text))
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse(statuses: list[dict], source_id: str, club_id: str | None) -> list[RawItem]:
    items: list[RawItem] = []
    for st in statuses:
        if st.get("reblog") or st.get("in_reply_to_id"):
            continue
        text = html_to_text(st.get("content", ""))
        url = st.get("url") or st.get("uri") or ""
        created = st.get("created_at")
        if not text or not url or not created:
            continue
        body = text
        for m in st.get("media_attachments") or []:
            alt = (m.get("description") or "").strip()
            if alt:
                body += f"\n\n{ALT_MARK} {alt}"
        items.append(RawItem(source_id, st.get("uri") or url, url, text.splitlines()[0], body,
                             iso(parse_iso(created)), club_id))
    return items


def _statuses(acct: str, api: str, limit: int) -> list[dict]:
    acc = http.get(f"{api}/api/v1/accounts/lookup", params={"acct": acct}).json()
    return http.get(f"{api}/api/v1/accounts/{acc['id']}/statuses",
                    params={"limit": limit, "exclude_replies": "true", "exclude_reblogs": "true"}).json()


def statuses(acct: str, api: str = DEFAULT_API, limit: int = 40) -> list[dict]:
    """Posts eines Kontos. Kennt der große Server das Konto nicht, direkt beim Heimatserver fragen."""
    try:
        return _statuses(acct, api, limit)
    except Exception:
        user, _, domain = acct.partition("@")
        if not domain or f"https://{domain}" == api:
            raise
        return _statuses(user, f"https://{domain}", limit)


def fetch(source) -> list[RawItem]:
    raw = source.raw
    return parse(statuses(raw["acct"], raw.get("api", DEFAULT_API)), source.id, raw.get("club"))
