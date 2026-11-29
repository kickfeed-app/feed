"""Überwachung: Fällt eine Quelle aus, legt das System ein GitHub-Issue an (GitHub schickt
dazu eine E-Mail). Liefert die Quelle wieder, wird das Issue mit Kommentar geschlossen.

Läuft im Workflow nach jedem Lauf (`python -m kickfeed monitor`), braucht GITHUB_TOKEN
mit Recht "issues: write". Ohne Token passiert nichts (z. B. lokal).
"""

from __future__ import annotations

import logging
import os

import requests

from . import config, db, site
from .timeutil import now_utc

log = logging.getLogger("kickfeed")
LABEL = "quelle-ausfall"
TITLE_PREFIX = "⚠ Quelle liefert nichts: "
API = "https://api.github.com"


class GitHub:
    def __init__(self, token: str, repo: str):
        self.repo = repo
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})

    def open_issues(self) -> list[dict]:
        r = self.s.get(f"{API}/repos/{self.repo}/issues", params={"state": "open", "labels": LABEL}, timeout=20)
        r.raise_for_status()
        return r.json()

    def create(self, title: str, body: str) -> None:
        r = self.s.post(f"{API}/repos/{self.repo}/issues",
                        json={"title": title, "body": body, "labels": [LABEL]}, timeout=20)
        r.raise_for_status()

    def close(self, number: int, comment: str) -> None:
        self.s.post(f"{API}/repos/{self.repo}/issues/{number}/comments", json={"body": comment}, timeout=20)
        r = self.s.patch(f"{API}/repos/{self.repo}/issues/{number}", json={"state": "closed"}, timeout=20)
        r.raise_for_status()


def sync(health: list[dict], gh) -> dict[str, list[str]]:
    """Issues an den Zustand der Quellen anpassen. Gibt zurück, was geöffnet/geschlossen wurde."""
    open_by_name = {i["title"][len(TITLE_PREFIX):]: i for i in gh.open_issues() if i["title"].startswith(TITLE_PREFIX)}
    opened, closed = [], []
    for h in health:
        name = h["name"]
        if not h["ok"] and name not in open_by_name:
            body = (f"**{name}** hat seit {h['last_ok']} nichts erfolgreich geliefert.\n\n"
                    f"Letzter Fehler: `{h['error'] or 'keiner gemeldet'}`\n\n"
                    "Mögliche Gründe: Seite umgebaut, Abruf blockiert, Quelle offline. "
                    "Der Feed läuft weiter, aber ohne diese Quelle.\n\n"
                    "Dieses Issue schließt sich automatisch, sobald die Quelle wieder liefert.")
            gh.create(TITLE_PREFIX + name, body)
            opened.append(name)
        elif h["ok"] and name in open_by_name:
            gh.close(open_by_name[name]["number"], f"✅ {name} liefert wieder (zuletzt erfolgreich {h['last_ok']}).")
            closed.append(name)
    return {"geöffnet": opened, "geschlossen": closed}


def run(db_path) -> dict:
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        log.info("Überwachung übersprungen (kein GITHUB_TOKEN)")
        return {}
    conn = db.connect(db_path)
    try:
        health = site.health(conn, config.load_sources(), config.load_rules(), now_utc())
    finally:
        conn.close()
    result = sync(health, GitHub(token, repo))
    log.info("Überwachung: %s", result)
    return result
