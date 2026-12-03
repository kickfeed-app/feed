"""KI-Auswertung (Lernen Stufe 1).

Ein Sprachmodell (Groq, OpenAI-kompatible Schnittstelle) bewertet Meldungen zusätzlich zu den
Stichwortregeln. Es bekommt dabei automatisch Andis bisherige Korrekturen und die festen
Lern-Beispiele (config/ki_beispiele.yaml) mit – jede neue Korrektur macht die KI also besser,
ohne dass jemand eine Regel schreiben muss.

Modus (rules.yaml -> ki.modus):
  aus      – nichts passiert
  schatten – die KI bewertet nur; Ergebnis landet in der Tabelle llm_reviews und im Admin-Modus
             ("KI-Abgleich"), der Feed bleibt unverändert
  (aktiv   – später: KI entscheidet bei Abweichungen mit)

Ohne GROQ_API_KEY (GitHub-Secret) passiert ebenfalls nichts.
Es werden nur Titel und Text öffentlicher Meldungen geschickt, keine persönlichen Daten.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import timedelta
from pathlib import Path

import yaml

from .fetchers import http
from .timeutil import iso

log = logging.getLogger(__name__)

API_URL = "https://api.groq.com/openai/v1/chat/completions"
# Bei jeder Änderung am Prompt erhöhen: gespeicherte KI-Ergebnisse werden dann neu geholt.
PROMPT_VERSION = "3"
REVIEW_DECISIONS = ("neu", "update", "wartet", "unklar")
NO_STATUS = "keiner"


def settings(rules) -> dict:
    cfg = dict(getattr(rules, "ki", None) or {})
    cfg.setdefault("modus", "aus")
    cfg.setdefault("modell", "openai/gpt-oss-120b")
    cfg.setdefault("pro_anfrage", 8)
    cfg.setdefault("max_pro_lauf", 40)
    cfg.setdefault("max_pro_tag", 300)
    cfg.setdefault("max_korrektur_beispiele", 25)
    cfg.setdefault("denkaufwand", "low")      # gpt-oss: Denk-Tokens zählen zum Minutenlimit
    cfg.setdefault("pause_sekunden", 20)      # zwischen zwei Anfragen (Tokens-pro-Minute-Limit)
    return cfg


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------
def _status_list(rules) -> str:
    lines = []
    for s in rules.statuses:
        lines.append(f"- {s.key}: {s.label}")
    lines.append(f"- {NO_STATUS}: Spieler erwähnt, aber keine neue Fantasy-relevante Info")
    return "\n".join(lines)


def load_examples(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("beispiele") or [])


def correction_examples(conn, corrections: list[dict], limit: int) -> list[dict]:
    """Andis Korrekturen als Beispiele: Meldungstext aus der Datenbank + was richtig gewesen wäre."""
    out = []
    for c in reversed(corrections):                       # neueste zuerst
        if len(out) >= limit:
            break
        if str(c.get("lernen", "ja")).lower() in ("nein", "false", "no"):
            continue                                       # Anzeige-Korrektur ohne Lernbeispiel (z. B. Güther)
        row = None
        if c.get("meldung_id"):
            row = conn.execute("SELECT title, body FROM raw_items WHERE id = ?", (c["meldung_id"],)).fetchone()
        if row is None:
            row = conn.execute(
                """SELECT r.title, r.body FROM story_sources s JOIN raw_items r ON r.id = s.item_id
                   WHERE s.story_id = ? ORDER BY r.published_at LIMIT 1""", (c.get("story"),)).fetchone()
        if row is None:
            continue
        text = f"{row['title']}\n{(row['body'] or '')[:400]}".strip()
        out.append({"text": text, "korrektur": f"{c.get('falsch')}: {c.get('richtig', '')}".strip(": "),
                    "grund": c.get("grund", "")})
    return out


def build_prompt(items: list[dict], rules, examples: list[dict], corr_examples: list[dict]) -> list[dict]:
    system = (
        "Du wertest Fußball-Meldungen für Kickfeed aus, einen Bundesliga-News-Feed für Kickbase-Spieler. "
        "Für jede Meldung bestimmst du, welche Bundesliga-Spieler eine NEUE, für Fantasy-Spieler relevante "
        "Information betrifft und welchen Status sie haben.\n\n"
        f"Erlaubte Status:\n{_status_list(rules)}\n\n"
        "Wichtige Regeln:\n"
        "- Nur aktuelle Neuigkeiten. Rückblicke, Interviews über alte Wechsel, Spielberichte ohne neue Info: keiner.\n"
        "- Eine Auswechslung im Spiel ('Wir wechseln: A kommt für B', 'Trainer wechselt zum ersten Mal: ⬅️ A ➡️ B', "
        "Minutenangabe wie '(64.)') ist KEIN Transfer.\n"
        "- 'Comeback' im Spielverlauf (Aufholjagd) ist keine Rückkehr eines Spielers.\n"
        "- Künftige oder hypothetische Rückkehr ('sobald X zurück ist', 'nach X' Rückkehr') ist keine Kader-Meldung.\n"
        "- Ein Status gehört nur dem Spieler, den er betrifft ('Urbig auch nach der Rückkehr von Neuer im Tor' "
        "-> Urbig bekommt keinen Status).\n"
        "- Vermutungen, Gerüchte, 'könnte', 'dürfte', Fragen -> vermutung=true.\n"
        "- Verneinung ('nicht im Mannschaftstraining', 'keine Verletzung') -> verneint=true.\n"
        "- ausfall = Spieler fehlt sicher für mindestens ein Spiel: 'fällt aus', 'fehlt', 'Pause von X Wochen', "
        "'out for', Operation, eindeutige Diagnose (Muskelfaserriss, Kreuzbandriss …). "
        "verletzt = verletzt, aber ob er ausfällt ist offen ('wird untersucht', 'Schlag abbekommen').\n"
        "- Fehlt ein Spieler wegen einer Sperre: Status sperre, nicht ausfall.\n"
        "- Entwarnung ist wichtig: 'nicht verletzt', 'keine Verletzung', 'Entwarnung', 'Untersuchung ohne Befund', "
        "'did not suffer any injury' -> verletzt mit verneint=true (gute Nachricht für Fantasy-Spieler).\n"
        "- Training ist wichtig: 'wieder (Teile des) Mannschaftstraining(s)', 'trainiert wieder mit dem Team' -> "
        "mannschaftstraining; 'individuell', 'Laufeinheit' -> lauftraining; 'Reha' -> reha.\n"
        "- Kurzfristige Änderung ('X ersetzt Y vor dem Anpfiff', 'Y fehlt kurzfristig') -> Y ausfall.\n"
        "- Spielernamen: so wie im Text (auch nur Nachname oder Hashtag wie #Grüll -> 'Grüll').\n"
        "- Aufstellungen für Pokal, Europapokal, Testspiele zählen nicht.\n"
        "- Verwende den vollen Spielernamen wie im Text. Erfinde nichts, was nicht im Text steht.\n\n"
        "Antworte NUR mit JSON: {\"ergebnisse\": [{\"id\": <id>, \"befunde\": [{\"spieler\": \"Name\", "
        "\"status\": \"<status>\", \"verneint\": false, \"vermutung\": false, \"detail\": \"kurz, eigene Worte\"}]}]}. "
        "Leere Liste, wenn nichts Relevantes drinsteht."
    )
    shots = []
    for ex in examples:
        shots.append(f"Meldung: {ex['text']}\nRichtig: {json.dumps(ex['richtig'], ensure_ascii=False)}")
    for ex in corr_examples:
        shots.append(f"Meldung: {ex['text']}\nAndis Korrektur: {ex['korrektur']}"
                     + (f" (Grund: {ex['grund']})" if ex.get("grund") else ""))
    if shots:
        system += "\n\nBeispiele und frühere Korrekturen (daraus lernen):\n\n" + "\n\n".join(shots)
    user = "\n\n".join(f"[id {it['id']}] {it['title']}\n{(it['body'] or '')[:700]}" for it in items)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ---------------------------------------------------------------------------
# Aufruf und Auswertung
# ---------------------------------------------------------------------------
def call(messages: list[dict], model: str, key: str, effort: str = "low") -> dict:
    payload = {"model": model, "messages": messages, "temperature": 0, "response_format": {"type": "json_object"}}
    if model.startswith("openai/gpt-oss"):
        payload["reasoning_effort"] = effort
    for attempt in range(2):
        try:
            resp = http.post(API_URL, json=payload, headers={"Authorization": f"Bearer {key}"})
            break
        except Exception as exc:
            r = getattr(exc, "response", None)
            if attempt == 0 and r is not None and r.status_code == 429:
                wait = min(65.0, float(r.headers.get("retry-after", 30) or 30))
                log.info("KI-Limit erreicht, warte %.0f s", wait)
                time.sleep(wait)
                continue
            raise
    content = resp.json()["choices"][0]["message"]["content"]
    return json.loads(content)


def map_findings(result: dict, item, index, rules) -> list[dict]:
    """KI-Befunde auf unsere Spieler-IDs und Status abbilden (Unbekanntes wird verworfen)."""
    valid = {s.key for s in rules.statuses}
    out = []
    for b in result.get("befunde") or []:
        status = str(b.get("status", "")).strip()
        if status == NO_STATUS or status not in valid:
            continue
        name = str(b.get("spieler", "")).strip()
        hint = {item["club_hint"]} if item["club_hint"] else set()
        players, _amb = index.resolve_players(name, hint)
        if len(players) != 1:
            continue
        out.append({"player_id": players[0].id, "status": status, "verneint": bool(b.get("verneint")),
                    "vermutung": bool(b.get("vermutung")), "detail": str(b.get("detail", ""))[:80]})
    return out


def rule_findings(conn, item_id: int) -> set[tuple[str, str]]:
    rows = conn.execute(
        "SELECT player_id, status FROM decisions WHERE item_id = ? AND player_id IS NOT NULL AND status != ''",
        (item_id,)).fetchall()
    return {(r["player_id"], r["status"]) for r in rows}


def check_prompt_version(conn) -> None:
    """Prompt geändert -> alte KI-Ergebnisse verwerfen (werden mit dem neuen Prompt neu geholt)."""
    from . import db
    if db.get_meta(conn, "ki_prompt_version") != PROMPT_VERSION:
        conn.execute("DELETE FROM llm_reviews")
        db.set_meta(conn, "ki_prompt_version", PROMPT_VERSION)


def budget(conn, cfg, now) -> int:
    today = iso(now)[:10]
    done_today = conn.execute("SELECT COUNT(*) FROM llm_reviews WHERE created_at >= ?", (today,)).fetchone()[0]
    return max(0, min(cfg["max_pro_lauf"], cfg["max_pro_tag"] - done_today))


def ensure_reviews(conn, items: list, rule_sets: dict, index, rules, corrections: list[dict], examples_path: Path,
                   now, key: str, limit: int | None = None) -> int:
    """Meldungen ohne KI-Ergebnis prüfen lassen (gebündelt, mit Pausen). Gibt die Anzahl geprüfter zurück."""
    cfg = settings(rules)
    todo = [it for it in items if conn.execute("SELECT 1 FROM llm_reviews WHERE item_id = ?", (it["id"],)).fetchone() is None]
    cap = budget(conn, cfg, now)
    todo = todo[:cap if limit is None else min(cap, limit)]
    if not todo:
        return 0
    examples = load_examples(examples_path)
    corr = correction_examples(conn, corrections, cfg["max_korrektur_beispiele"])
    reviewed = 0
    for start in range(0, len(todo), cfg["pro_anfrage"]):
        batch = todo[start:start + cfg["pro_anfrage"]]
        if start:
            time.sleep(cfg["pause_sekunden"])
        try:
            data = call(build_prompt([dict(it) for it in batch], rules, examples, corr), cfg["modell"], key,
                        cfg["denkaufwand"])
        except Exception as exc:                    # Limit, Netz, kaputtes JSON: Rest beim nächsten Lauf / Regeln
            log.warning("KI-Auswertung abgebrochen: %s", str(exc)[:120])
            break
        by_id = parse_results(data)
        for it in batch:
            raw = by_id.get(it["id"], {})
            found = map_findings(raw, it, index, rules)
            regel = sorted(rule_sets.get(it["id"], set()))
            same = {(f["player_id"], f["status"]) for f in found} == set(regel)
            conn.execute(
                """INSERT OR REPLACE INTO llm_reviews(item_id, model, result, agree, created_at, regeln, roh)
                   VALUES(?,?,?,?,?,?,?)""",
                (it["id"], cfg["modell"], json.dumps(found, ensure_ascii=False), int(same), iso(now),
                 json.dumps(regel), json.dumps(raw.get("befunde") or [], ensure_ascii=False)[:2000]))
            reviewed += 1
    return reviewed


def parse_results(data) -> dict[int, dict]:
    """KI-Antwort robust lesen: {"ergebnisse": [...]}, eine nackte Liste oder Unbrauchbares (-> leer)."""
    rows = data.get("ergebnisse") if isinstance(data, dict) else data
    out = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and str(r.get("id", "")).lstrip("-").isdigit():
            out[int(r["id"])] = r
    return out


def cached(conn, item_id: int) -> list[dict] | None:
    row = conn.execute("SELECT result FROM llm_reviews WHERE item_id = ?", (item_id,)).fetchone()
    return json.loads(row["result"]) if row else None


def is_active(rules) -> bool:
    return settings(rules)["modus"] == "aktiv" and bool(os.environ.get("GROQ_API_KEY"))


def review(conn, index, rules, corrections: list[dict], examples_path: Path, now, key: str | None = None) -> dict:
    cfg = settings(rules)
    key = key if key is not None else os.environ.get("GROQ_API_KEY", "")
    if cfg["modus"] == "aus" or not key:
        return {"ki": "aus" if cfg["modus"] == "aus" else "kein Schlüssel"}

    if cfg["modus"] != "schatten":
        return {"ki": cfg["modus"]}              # aktiv: Prüfung läuft schon in process()
    if budget(conn, cfg, now) == 0:
        return {"ki": "Tageslimit erreicht"}
    marks = ",".join("?" * len(REVIEW_DECISIONS))
    since = iso(now - timedelta(days=3))
    items = conn.execute(
        f"""SELECT DISTINCT r.* FROM raw_items r JOIN decisions d ON d.item_id = r.id
            WHERE d.decision IN ({marks}) AND r.published_at >= ?
              AND r.id NOT IN (SELECT item_id FROM llm_reviews)
            ORDER BY r.published_at DESC LIMIT ?""", (*REVIEW_DECISIONS, since, cfg["max_pro_lauf"])).fetchall()
    if not items:
        return {"ki": "nichts zu prüfen"}
    rule_sets = {it["id"]: rule_findings(conn, it["id"]) for it in items}
    reviewed = ensure_reviews(conn, items, rule_sets, index, rules, corrections, examples_path, now, key)
    agree = conn.execute(f"SELECT COUNT(*) FROM llm_reviews WHERE agree = 1 AND item_id IN ({','.join('?'*len(items))})",
                         [it["id"] for it in items]).fetchone()[0]
    return {"ki": cfg["modus"], "geprueft": reviewed, "einig": agree}


def disagreements(conn, now, hours: int = 48, names: dict | None = None, rules=None) -> dict:
    """Für den Admin-Modus: Wo sehen KI und Regeln etwas anderes?"""
    since = iso(now - timedelta(hours=hours))
    rows = conn.execute(
        """SELECT l.*, r.title, r.url, r.source_id FROM llm_reviews l JOIN raw_items r ON r.id = l.item_id
           WHERE l.created_at >= ? ORDER BY r.published_at DESC""", (since,)).fetchall()
    label = (lambda k: rules.status(k).label if rules and rules.status(k) else k)
    name = (lambda pid: (names or {}).get(pid, pid))
    out, same = [], 0
    for r in rows:
        found = json.loads(r["result"])
        regel_set = ({tuple(x) for x in json.loads(r["regeln"])} if r["regeln"]
                     else rule_findings(conn, r["item_id"]))  # Regel-Ergebnis zum Zeitpunkt der Prüfung
        if {(f["player_id"], f["status"]) for f in found} == regel_set:
            same += 1
            continue
        ki = [f"{name(f['player_id'])}: {label(f['status'])}{' (?)' if f.get('vermutung') else ''}"
              for f in found]
        regel = [f"{name(p)}: {label(s)}" for p, s in sorted(regel_set)]
        out.append({"url": r["url"], "quelle": r["source_id"], "ki": ", ".join(ki) or "nichts Relevantes",
                    "regeln": ", ".join(regel) or "nichts Relevantes"})
    return {"geprueft": len(rows), "einig": same, "uneinig": out[:30]}

