"""Höfliches Abrufen: erkennbarer User-Agent mit Kontakt, robots.txt beachten, Zeitlimits."""

from __future__ import annotations

import os
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

CONTACT = os.environ.get("KICKFEED_CONTACT", "kontakt-folgt")
USER_AGENT = f"KickfeedBot/0.2 (privates Fantasy-Projekt; Kontakt: {CONTACT})"
TIMEOUT = 20

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "de-DE,de;q=0.9"})
_robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}


class Blocked(Exception):
    """robots.txt verbietet den Abruf."""


def _robots_for(url: str) -> urllib.robotparser.RobotFileParser | None:
    parts = urlparse(url)
    host = f"{parts.scheme}://{parts.netloc}"
    if host not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            resp = _session.get(f"{host}/robots.txt", timeout=TIMEOUT)
            if resp.status_code >= 400:
                rp = None                       # keine robots.txt -> erlaubt
            else:
                rp.parse(resp.text.splitlines())
        except requests.RequestException:
            rp = None
        _robots[host] = rp
    return _robots[host]


def get(url: str, *, params: dict | None = None, check_robots: bool = True, retries: int = 1,
        timeout: float = TIMEOUT) -> requests.Response:
    if check_robots:
        rp = _robots_for(url)
        if rp is not None and not rp.can_fetch(USER_AGENT, url):
            raise Blocked(f"robots.txt verbietet {url}")
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = _session.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp
        except requests.RequestException as exc:   # ein zweiter Versuch, dann aufgeben
            last_exc = exc
            if attempt < retries:
                time.sleep(2)
    raise last_exc  # type: ignore[misc]


def post(url: str, *, json: dict, headers: dict | None = None, timeout: float = 60) -> requests.Response:
    """POST an eine API (z. B. KI-Auswertung). Kein robots.txt, kein zweiter Versuch (Limits schonen)."""
    resp = _session.post(url, json=json, headers=headers or {}, timeout=timeout)
    resp.raise_for_status()
    return resp
