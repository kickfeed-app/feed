"""Quellen-Adapter. Jeder Adapter liefert Rohmeldungen (RawItem) oder Spielplandaten."""

from dataclasses import dataclass


@dataclass
class RawItem:
    source_id: str
    external_id: str
    url: str
    title: str
    body: str
    published_at: str          # ISO, UTC
    club_hint: str | None = None
