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

    def open_issues(self, label: str = LABEL) -> list[dict]:
        r = self.s.get(f"{API}/repos/{self.repo}/issues", params={"state": "open", "labels": label}, timeout=20)
        r.raise_for_status()
        return r.json()

    def create(self, title: str, body: str, label: str = LABEL) -> None:
        r = self.s.post(f"{API}/repos/{self.repo}/issues",
                        json={"title": title, "body": body, "labels": [label]}, timeout=20)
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


# ---------------------------------------------------------------------------
# Sicherung im privaten Repo "daten": Fehlschlag und bald ablaufender Token melden
# ---------------------------------------------------------------------------
BACKUP_LABEL = "sicherung"
BACKUP_FAILED = "⚠ Datenbank-Sicherung fehlgeschlagen"
TOKEN_EXPIRING = "⏰ Schlüssel für die Sicherung läuft bald ab"
EXPIRY_WARN_DAYS = 14
RENEW_STEPS = (
    "So erneuerst du ihn (ca. 2 Minuten):\n"
    "1. github.com/settings/personal-access-tokens öffnen, auf `kickfeed-daten` tippen\n"
    "2. **Regenerate token**, neue Laufzeit (1 Jahr) wählen, neuen Token kopieren\n"
    "3. github.com/kickfeed-app/feed/settings/secrets/actions öffnen, bei `DATEN_TOKEN` auf den Stift, "
    "neuen Token einfügen, speichern\n\n"
    "Repo-Auswahl und Berechtigung bleiben erhalten. Dieses Issue schließt sich danach von selbst."
)


def token_expiry(token: str, owner: str):
    """Ablaufdatum des Tokens laut GitHub (Antwort-Header), None wenn unbekannt/unbegrenzt."""
    from datetime import datetime, timezone
    r = requests.get(f"{API}/repos/{owner}/daten",
                     headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                     timeout=20)
    raw = r.headers.get("github-authentication-token-expiration", "")
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S UTC"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def backup_sync(ok: bool, expiry, now, gh) -> dict[str, list[str]]:
    open_by_title = {i["title"]: i for i in gh.open_issues(BACKUP_LABEL)}
    opened, closed = [], []
    if not ok and BACKUP_FAILED not in open_by_title:
        gh.create(BACKUP_FAILED,
                  "Die Datenbank konnte nicht ins private Repo `daten` gesichert werden.\n\n"
                  "Der Feed läuft weiter, aber ohne dauerhafte Sicherung. Häufigster Grund: der Schlüssel "
                  "`DATEN_TOKEN` ist abgelaufen oder hat keinen Schreibzugriff mehr.\n\n" + RENEW_STEPS,
                  BACKUP_LABEL)
        opened.append(BACKUP_FAILED)
    elif ok and BACKUP_FAILED in open_by_title:
        gh.close(open_by_title[BACKUP_FAILED]["number"], "✅ Sicherung klappt wieder.")
        closed.append(BACKUP_FAILED)
    if expiry is not None:
        days = (expiry - now).days
        if days < EXPIRY_WARN_DAYS and TOKEN_EXPIRING not in open_by_title:
            gh.create(TOKEN_EXPIRING,
                      f"Der Schlüssel `DATEN_TOKEN` für die Sicherung läuft am **{expiry:%d.%m.%Y}** ab "
                      f"(in {max(days, 0)} Tagen). Danach stoppt die Sicherung.\n\n" + RENEW_STEPS,
                      BACKUP_LABEL)
            opened.append(TOKEN_EXPIRING)
        elif days >= EXPIRY_WARN_DAYS and TOKEN_EXPIRING in open_by_title:
            gh.close(open_by_title[TOKEN_EXPIRING]["number"],
                     f"✅ Neuer Schlüssel gilt bis {expiry:%d.%m.%Y}.")
            closed.append(TOKEN_EXPIRING)
    return {"geöffnet": opened, "geschlossen": closed}


def backup_check(ok: bool) -> dict:
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    daten = os.environ.get("DATEN_TOKEN")
    if not token or not repo or not daten:
        return {}
    try:
        expiry = token_expiry(daten, repo.split("/")[0])
    except requests.RequestException:
        expiry = None
    result = backup_sync(ok, expiry, now_utc(), GitHub(token, repo))
    log.info("Sicherung: %s (Schlüssel gültig bis %s)", result, expiry.date() if expiry else "unbekannt")
    return result

