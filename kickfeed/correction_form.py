"""Korrektur-Formular (GitHub-Issue) -> Eintrag in config/korrekturen.yaml.

Ablauf im Workflow "Korrektur übernehmen":
1. Andi tippt im Admin-Modus auf ✎ -> vorausgefülltes Issue-Formular -> absenden.
2. Dieses Modul liest das Formular, prüft es gegen die Datenbank (Story vorhanden?
   Spieler bekannt? Symbol/Status gültig?) und hängt einen Eintrag an korrekturen.yaml.
3. Der Workflow committet, baut den Feed neu und antwortet im Issue.

Nur Issues von Admins/Mitgliedern des Repos werden übernommen.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from .config import Rules
from .text import fold

ALLOWED_AUTHORS = {"OWNER", "MEMBER", "COLLABORATOR"}

LABELS = {
    "Story-ID": "story",
    "Aktuell im Feed": "aktuell",
    "Was ist falsch?": "falsch",
    "Was ist richtig?": "richtig",
    "Kommentar (optional)": "grund",
}
FALSCH = {
    "Symbol ist falsch": "symbol",
    "Status ist falsch": "status",
    "Detailzeile ist falsch": "detail",
    "Falscher Spieler": "spieler",
    "Nicht relevant (ausblenden)": "nicht_relevant",
    "Doppelt (Duplikat)": "duplikat",
    "Komplett falsch (löschen)": "loeschen",
}
SYMBOL_WORDS = {
    "↑": "↑", "gut": "↑", "hoch": "↑", "pfeil hoch": "↑", "up": "↑",
    "↓": "↓", "schlecht": "↓", "runter": "↓", "pfeil runter": "↓", "down": "↓",
    "→": "→", "neutral": "→", "rechts": "→",
    "?": "?", "unklar": "?", "fragezeichen": "?",
}


@dataclass
class Result:
    ok: bool
    message: str
    entry: dict | None = None


def parse_body(body: str) -> dict[str, str]:
    """Antworten eines GitHub-Issue-Formulars: '### Frage' gefolgt von der Antwort."""
    out: dict[str, str] = {}
    parts = re.split(r"^###\s+(.+?)\s*$", body or "", flags=re.M)
    for i in range(1, len(parts) - 1, 2):
        key = LABELS.get(parts[i].strip())
        if not key:
            continue
        val = re.split(r"\n\s*---\s*\n", parts[i + 1])[0].strip()     # angehängte Fußzeilen abschneiden
        if val in ("_No response_", "_Keine Antwort_", "None"):
            val = ""
        out[key] = val
    return out


def _status_key(value: str, rules: Rules) -> str | None:
    v = fold(value).strip()
    for s in rules.statuses:
        if v in (fold(s.key), fold(s.label)):
            return s.key
    aliases = {"verletzt": "ausfall", "faellt aus": "ausfall", "ausfall": "ausfall", "training": "mannschaftstraining",
               "kader": "kader", "fit": "kader", "gesperrt": "sperre", "sperre": "sperre"}
    return aliases.get(v)


def _strip_name(text: str, story, conn, cut: bool = True) -> str:
    """'Michael Olise vor Kaderrückkehr' -> 'Vor Kaderrückkehr' (Name steht auf der Karte schon)."""
    t = text.strip()
    if story["player_id"]:
        row = conn.execute("SELECT name FROM players WHERE id = ?", (story["player_id"],)).fetchone()
        if row:
            for name in (row["name"], row["name"].split()[-1]):
                if fold(t).startswith(fold(name)):
                    t = t[len(name):].lstrip(" ·:-–,")
                    break
    t = t[:1].upper() + t[1:]
    return t[:60].strip() if cut else t.strip()


_EXPLAIN_WORDS = {"ist", "sind", "war", "weil", "untertrieben", "übertrieben", "eigentlich", "sondern", "stimmt"}
MAX_CARD_WORDS = 6


def _looks_like_explanation(text: str) -> bool:
    """Ein ganzer Satz mit Begründung statt kurzem Kartentext (Potulski #7, 12/2026)."""
    words = re.findall(r"[\wäöüÄÖÜß-]+", text)
    if len(words) > MAX_CARD_WORDS:
        return True
    if re.search(r"[.!?]\s+\S", text):          # zwei Sätze
        return True
    return bool({w.lower() for w in words} & _EXPLAIN_WORDS)


EXPLAIN_HINT = (
    "Unter „Was ist richtig?“ steht ein ganzer Satz bzw. eine Begründung. Dort bitte nur den **kurzen Text** "
    "eintragen, der auf der Karte stehen soll, z. B. „Fällt aus“ oder bei der Detailzeile "
    "„Schwere Oberschenkelverletzung · längere Zeit“. Die Begründung gehört in „Kommentar“. "
    "Issue einfach bearbeiten, dann prüfe ich neu."
)


def build_entry(fields: dict[str, str], conn, rules: Rules, today: date) -> Result:
    sid = fields.get("story", "").strip()
    if not sid:
        return Result(False, "Keine Story-ID angegeben.")
    story = conn.execute("SELECT * FROM stories WHERE id = ?", (sid,)).fetchone()
    if not story:
        return Result(False, f"Story-ID `{sid}` gibt es nicht (mehr). Vielleicht wurde der Feed inzwischen neu ausgewertet.")
    falsch = FALSCH.get(fields.get("falsch", "").strip())
    if not falsch:
        return Result(False, "Bitte bei „Was ist falsch?“ eine Option auswählen.")
    raw = fields.get("richtig", "").strip()
    richtig = ""
    if falsch == "symbol":
        richtig = SYMBOL_WORDS.get(raw.lower(), "")
        if not richtig:
            return Result(False, f"Symbol `{raw}` verstehe ich nicht. Erlaubt: ↑ ↓ → ? oder gut/schlecht/neutral/unklar.")
    elif falsch == "status":
        richtig = _status_key(raw, rules) or ""
        if not richtig:
            # Kein bekannter Status: Andis Text wird als Anzeige übernommen (statt abzulehnen),
            # aber nur, wenn es nach Kartentext aussieht und nicht nach einer Erklärung.
            if _looks_like_explanation(_strip_name(raw, story, conn, cut=False)):
                return Result(False, EXPLAIN_HINT)
            text = _strip_name(raw, story, conn)
            if not text:
                return Result(False, "Bitte unter „Was ist richtig?“ eintragen, was auf der Karte stehen soll.")
            falsch, richtig = "anzeige", text
    elif falsch == "detail":
        text = _strip_name(raw, story, conn, cut=False)
        if not text:
            return Result(False, "Bitte unter „Was ist richtig?“ die richtige Detailzeile eintragen, "
                          "z. B. „Muskelfaserriss · 3 Wochen“.")
        if _looks_like_explanation(text.replace("·", " ")):
            return Result(False, EXPLAIN_HINT)
        richtig = _strip_name(raw, story, conn)
    elif falsch == "spieler":
        row = conn.execute("SELECT id FROM players WHERE lower(name) = lower(?)", (raw,)).fetchall()
        if len(row) != 1:
            found = conn.execute("SELECT id FROM players WHERE id = ?", (raw,)).fetchone()
            if not found:
                return Result(False, f"Spieler `{raw}` nicht eindeutig gefunden. Bitte den vollen Namen angeben. "
                              "Betrifft die Meldung gar keinen Spieler (z. B. einen Trainer), wähl stattdessen "
                              "„Komplett falsch (löschen)“. Du kannst dieses Issue einfach bearbeiten, dann prüfe ich neu.")
            richtig = found["id"]
        else:
            richtig = row[0]["id"]
    elif falsch == "duplikat" and raw:
        if not conn.execute("SELECT 1 FROM stories WHERE id = ?", (raw,)).fetchone():
            return Result(False, f"Die angegebene richtige Karte `{raw}` gibt es nicht.")
        richtig = raw
    entry = {"story": sid, "falsch": falsch}
    if richtig:
        entry["richtig"] = richtig
    first = conn.execute(
        """SELECT r.id FROM story_sources s JOIN raw_items r ON r.id = s.item_id
           WHERE s.story_id = ? ORDER BY r.published_at LIMIT 1""", (sid,)).fetchone()
    if first:
        entry["meldung_id"] = first["id"]          # die KI lernt mit dieser Meldung als Beispiel
    entry["grund"] = fields.get("grund", "").strip() or "per ✎-Formular"
    entry["datum"] = today.isoformat()
    return Result(True, "ok", entry)


def append(path: Path, entry: dict) -> None:
    """Eintrag an korrekturen.yaml anhängen, Kommentare oben bleiben erhalten."""
    text = path.read_text(encoding="utf-8")
    block = yaml.safe_dump([entry], allow_unicode=True, sort_keys=False, default_flow_style=False)
    if re.search(r"^korrekturen:\s*\[\]\s*$", text, flags=re.M):
        text = re.sub(r"^korrekturen:\s*\[\]\s*$", "korrekturen:\n" + block.rstrip("\n"), text, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n" + block.rstrip("\n")
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))         # Datei muss lesbar bleiben
    assert isinstance(data.get("korrekturen"), list)


def describe(entry: dict) -> str:
    what = {"symbol": "Symbol", "status": "Status", "spieler": "Spieler", "anzeige": "Anzeige",
            "detail": "Detailzeile",
            "nicht_relevant": "ausgeblendet (nicht relevant)",
            "duplikat": "als Duplikat ausgeblendet", "loeschen": "gelöscht"}[entry["falsch"]]
    if "richtig" in entry and entry["falsch"] in ("symbol", "status", "spieler", "anzeige", "detail"):
        return f"{what} → **{entry['richtig']}**"
    return what


ADMIN_PERMISSIONS = {"admin", "maintain", "write"}


def github_permission(repo: str, user: str, token: str) -> str:
    """Recht des Nutzers am Repo laut GitHub (admin/maintain/write/triage/read/none)."""
    import requests
    r = requests.get(f"https://api.github.com/repos/{repo}/collaborators/{user}/permission",
                     headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}, timeout=20)
    return r.json().get("permission", "none") if r.ok else "none"


def is_admin(issue: dict, permission_lookup=None) -> bool:
    """author_association reicht nicht: bei privater Org-Mitgliedschaft meldet GitHub dort 'NONE'.
    Deshalb zusätzlich das tatsächliche Recht am Repo abfragen."""
    if issue.get("author_association") in ALLOWED_AUTHORS:
        return True
    user = (issue.get("user") or {}).get("login", "")
    return bool(user and permission_lookup and permission_lookup(user) in ADMIN_PERMISSIONS)


def run(event_path: str, db_conn, rules: Rules, yaml_path: Path, result_path: Path, today: date | None = None,
        permission_lookup=None) -> Result:
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    issue = event.get("issue") or {}
    if issue.get("state") == "closed":
        res = Result(False, "Dieses Issue ist schon erledigt.")
        result_path.write_text(json.dumps({"ok": False, "message": res.message, "entry": None}), encoding="utf-8")
        return res
    if not is_admin(issue, permission_lookup):
        res = Result(False, "Korrekturen werden nur von Admins des Projekts automatisch übernommen.")
    else:
        res = build_entry(parse_body(issue.get("body") or ""), db_conn, rules, today or date.today())
        if res.ok:
            append(yaml_path, res.entry)
            res.message = f"✅ Übernommen: `{res.entry['story']}`: {describe(res.entry)}. Der Feed wird gerade neu gebaut (1–2 Minuten)."
    result_path.write_text(json.dumps({"ok": res.ok, "message": res.message, "entry": res.entry},
                                      ensure_ascii=False), encoding="utf-8")
    return res
