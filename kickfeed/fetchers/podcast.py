"""Podcasts als Quelle (Andi, 03.12.2026): Gamechanger am Donnerstag (LigaInsider), Fernschuss (Kickbase Guide).

Ablauf pro neuer Folge:
1. offener RSS-Feed des Podcasts (nicht Spotify selbst: dort sind Auslesen und KI-Auswertung verboten)
2. Audio laden, mit ffmpeg auf Sprachqualität verkleinern (16 kHz, mono) und in 20-Minuten-Stücke teilen,
   weil Groq kostenlos nur 25 MB pro Datei annimmt
3. Abschrift über Groq (Whisper, kostenlos 8 Stunden Audio pro Tag)
4. Abschrift in Abschnitte von etwa 700 Zeichen teilen; jeder Abschnitt wird eine Rohmeldung mit Minutenangabe,
   die Regeln und KI wie jede andere Meldung auswerten.

Die Abschrift bleibt nur in der privaten Datenbank, angezeigt wird nie etwas daraus (nur eigene Faktenzeile + Link
zur Folge). Podcasts sind meist Meinung, deshalb in sources.yaml immer `vertrauen: niedrig`.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from . import RawItem, http
from ..timeutil import iso, now_utc, parse_iso

log = logging.getLogger(__name__)

TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MODEL = "whisper-large-v3-turbo"
CHUNK_SECONDS = 20 * 60
WINDOW_CHARS = 700
MAX_DOWNLOAD_MB = 400
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


class RateLimited(Exception):
    """Groq-Limit erreicht (Audio-Sekunden pro Stunde/Tag) -> Folge später noch einmal versuchen."""


def parse_feed(xml_bytes: bytes) -> list[dict]:
    """Folgen aus dem RSS-Feed: guid, Titel, Link, Datum, Audio-Adresse (neueste zuerst)."""
    root = ET.fromstring(xml_bytes)
    out = []
    for e in root.findall("./channel/item"):
        enc = e.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        pub = (e.findtext("pubDate") or "").strip()
        try:
            published = iso(parsedate_to_datetime(pub).astimezone(timezone.utc))
        except Exception:                       # noqa: BLE001
            continue
        guid = (e.findtext("guid") or enc.get("url")).strip()
        out.append({
            "guid": guid, "title": (e.findtext("title") or "").strip(),
            "link": (e.findtext("link") or "").strip() or enc.get("url"),
            "published": published, "audio": enc.get("url"),
            "duration": (e.findtext(f"{ITUNES}duration") or "").strip(),
        })
    out.sort(key=lambda x: x["published"], reverse=True)
    return out


def windows(segments: list[dict], chars: int = WINDOW_CHARS) -> list[tuple[int, str]]:
    """Abschnitte aus Whisper-Segmenten: (Startminute, Text). Der letzte Satz des vorigen Abschnitts wird
    vorangestellt, damit "Er trainiert wieder" den Namen aus dem Satz davor behält."""
    out, buf, start, prev_tail = [], [], None, ""
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        if start is None:
            start = int(float(seg.get("start", 0)) // 60)
        buf.append(text)
        if sum(len(t) + 1 for t in buf) >= chars:
            body = " ".join(buf)
            out.append((start, f"{prev_tail} {body}".strip()))
            prev_tail, buf, start = buf[-1], [], None
    if buf:
        out.append((start or 0, f"{prev_tail} {' '.join(buf)}".strip()))
    return out


def _download(url: str, target: Path) -> None:
    rp = http._robots_for(url)
    if rp is not None and not rp.can_fetch(http.USER_AGENT, url):
        raise http.Blocked(f"robots.txt verbietet {url}")
    size = 0
    with http._session.get(url, stream=True, timeout=60, allow_redirects=True) as resp:
        resp.raise_for_status()
        with target.open("wb") as fh:
            for block in resp.iter_content(1 << 16):
                size += len(block)
                if size > MAX_DOWNLOAD_MB << 20:
                    raise ValueError("Folge zu groß")
                fh.write(block)


def _ffmpeg() -> str:
    """ffmpeg vom System oder aus dem Python-Paket imageio-ffmpeg (auf den GitHub-Servern fehlt es)."""
    import shutil
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _split(src: Path, workdir: Path) -> list[Path]:
    """Sprachqualität (16 kHz mono, 32 kbit/s mp3) in 20-Minuten-Stücken: ca. 5 MB pro Stück."""
    pattern = workdir / "teil_%03d.mp3"
    subprocess.run(
        [_ffmpeg(), "-loglevel", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
         "-f", "segment", "-segment_time", str(CHUNK_SECONDS), "-reset_timestamps", "1", str(pattern)],
        check=True, timeout=600)
    return [p for p in sorted(workdir.glob("teil_*.mp3")) if p.stat().st_size > 20_000]   # Mini-Rest am Ende weg


def _transcribe(part: Path, key: str) -> list[dict]:
    with part.open("rb") as fh:
        resp = requests.post(
            TRANSCRIBE_URL, headers={"Authorization": f"Bearer {key}"},
            data={"model": MODEL, "language": "de", "response_format": "verbose_json", "temperature": "0"},
            files={"file": (part.name, fh, "audio/mpeg")}, timeout=300)
    if resp.status_code == 429:
        raise RateLimited(resp.headers.get("retry-after", ""))
    resp.raise_for_status()
    return resp.json().get("segments") or []


def transcribe_episode(audio_url: str, key: str) -> list[dict]:
    """Ganze Folge -> Whisper-Segmente mit Startzeit in Sekunden ab Folgenbeginn."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        src = work / "folge"
        _download(audio_url, src)
        segments = []
        for i, part in enumerate(_split(src, work)):
            offset = i * CHUNK_SECONDS
            for seg in _transcribe(part, key):
                segments.append({"start": float(seg.get("start", 0)) + offset, "text": seg.get("text", "")})
        return segments


def collect(conn, source, now=None, key: str | None = None) -> list[RawItem]:
    """Höchstens eine neue Folge pro Lauf (Groq-Limit: 2 Stunden Audio pro Stunde). Nur Folgen der letzten
    `max_alter_tage` Tage (Standard 7); ältere werden nur als bekannt vermerkt."""
    now = now or now_utc()
    key = key or os.environ.get("GROQ_API_KEY", "")
    if not key:
        log.info("%s: kein GROQ_API_KEY, Podcast übersprungen", source.name)
        return []
    episodes = parse_feed(http.get(source.raw["url"]).content)
    max_age = float(source.raw.get("max_alter_tage", 7))
    for ep in episodes:
        row = conn.execute("SELECT status FROM podcast_episodes WHERE source_id = ? AND guid = ?",
                           (source.id, ep["guid"])).fetchone()
        if row and row["status"] in ("fertig", "zu_alt", "fehler"):
            continue
        if (now - parse_iso(ep["published"])).total_seconds() > max_age * 86400:
            conn.execute("INSERT OR REPLACE INTO podcast_episodes(source_id, guid, title, published_at, status, updated_at) "
                         "VALUES(?,?,?,?,?,?)", (source.id, ep["guid"], ep["title"], ep["published"], "zu_alt", iso(now)))
            continue
        try:
            segments = transcribe_episode(ep["audio"], key)
        except RateLimited:
            log.info("%s: Groq-Limit erreicht, Folge '%s' kommt später dran", source.name, ep["title"])
            return []
        except Exception as exc:               # noqa: BLE001
            tries = conn.execute("SELECT tries FROM podcast_episodes WHERE source_id = ? AND guid = ?",
                                 (source.id, ep["guid"])).fetchone()
            n = (tries["tries"] if tries else 0) + 1
            conn.execute("INSERT OR REPLACE INTO podcast_episodes(source_id, guid, title, published_at, status, tries, "
                         "error, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                         (source.id, ep["guid"], ep["title"], ep["published"], "fehler" if n >= 3 else "offen", n,
                          f"{type(exc).__name__}: {exc}"[:300], iso(now)))
            raise
        parts = windows(segments)
        conn.execute("INSERT OR REPLACE INTO podcast_episodes(source_id, guid, title, published_at, status, segments, "
                     "updated_at) VALUES(?,?,?,?,?,?,?)",
                     (source.id, ep["guid"], ep["title"], ep["published"], "fertig", len(segments), iso(now)))
        log.info("%s: Folge '%s' abgeschrieben, %d Abschnitte", source.name, ep["title"], len(parts))
        return [RawItem(
            source_id=source.id, external_id=f"{ep['guid']}#{i:03d}", url=ep["link"],
            title=f"{source.name}: {ep['title']} (ab Min. {minute})", body=text,
            published_at=ep["published"], club_hint=source.raw.get("club")) for i, (minute, text) in enumerate(parts)]
    return []
