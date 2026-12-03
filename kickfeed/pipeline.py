"""Ein Lauf: Spielerliste prüfen -> einsammeln -> auswerten -> Storys -> Website bauen."""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import config, corrections, db, lineup, llm, site, stories
from . import extract as extract_mod
from .extract import Finding, analyze
from .fetchers import RawItem, article, bluesky, club_sitemap, mastodon, openligadb, podcast, rss, sport1, wikipedia
from .players import Index, Player, make_player
from .timeutil import iso, now_utc, parse_iso

log = logging.getLogger("kickfeed")

FETCHERS = {"news_sitemap": sport1.fetch, "bluesky": bluesky.fetch, "rss": rss.fetch, "mastodon": mastodon.fetch}
SQUAD_MAX_AGE = timedelta(days=1)   # neue Spieler (z. B. nach Sperre) schnell erkennen


# ---------------------------------------------------------------------------
# Spielerliste
# ---------------------------------------------------------------------------
def refresh_players(conn, clubs, now: datetime, force: bool = False) -> None:
    last = db.get_meta(conn, "squads_updated")
    if not force and last and now - parse_iso(last) < SQUAD_MAX_AGE:
        return
    ok = 0
    for c in clubs:
        if not c.wikipedia_en:
            continue
        try:
            names = wikipedia.fetch_squad(c.wikipedia_en)
        except Exception as exc:                       # eine fehlende Mannschaft stoppt den Lauf nicht
            log.warning("Kader %s nicht geladen: %s", c.name, exc)
            continue
        if not names:
            log.warning("Kader %s: keine Spieler gefunden", c.name)
            continue
        conn.execute("DELETE FROM players WHERE club_id = ? AND source = 'wikipedia'", (c.id,))
        for n in names:
            p = make_player(n, c.id)
            conn.execute(
                "INSERT OR REPLACE INTO players(id, name, club_id, aliases, source, updated_at) VALUES(?,?,?,?,?,?)",
                (p.id, p.name, p.club_id, json.dumps(p.aliases, ensure_ascii=False), "wikipedia", iso(now)),
            )
        ok += 1
        log.info("Kader %s: %d Spieler", c.name, len(names))
    if ok:
        db.set_meta(conn, "squads_updated", iso(now))


def load_players(conn) -> list[Player]:
    players = {}
    for r in conn.execute("SELECT * FROM players").fetchall():
        # Aliase mit den aktuellen Regeln neu bilden (gespeicherte Liste kann älter sein)
        p = make_player(r["name"], r["club_id"])
        players[r["id"]] = Player(r["id"], r["name"], r["club_id"], p.aliases)
    for m in config.load_manual_players():          # manuelle Einträge haben Vorrang
        p = make_player(m["name"], m["club"], m.get("aliases") or [])
        if p.id in players:
            for a in p.aliases:
                if a not in players[p.id].aliases:
                    players[p.id].aliases.append(a)
        else:
            players[p.id] = p
    return list(players.values())


# ---------------------------------------------------------------------------
# Einsammeln
# ---------------------------------------------------------------------------
def _health(conn, source_id: str, now: datetime, ok: bool, items: int = 0, new: int = 0, error: str = "") -> None:
    conn.execute(
        """INSERT INTO source_health(source_id, last_attempt, last_success, last_items, last_new_items, last_error,
                                    first_attempt)
           VALUES(?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(source_id) DO UPDATE SET
             first_attempt = COALESCE(source_health.first_attempt, excluded.first_attempt),
             last_attempt = excluded.last_attempt,
             last_success = COALESCE(excluded.last_success, source_health.last_success),
             last_items = excluded.last_items,
             last_new_items = excluded.last_new_items,
             last_error = excluded.last_error""",
        (source_id, iso(now), iso(now) if ok else None, items, new, error[:200], iso(now)),
    )


def store_items(conn, items: list[RawItem], now: datetime, max_age_days: float) -> int:
    cutoff = now - timedelta(days=max_age_days)
    new = 0
    for it in items:
        if parse_iso(it.published_at) < cutoff:
            continue
        cur = conn.execute(
            """INSERT OR IGNORE INTO raw_items(source_id, external_id, url, title, body, published_at, fetched_at, club_hint)
               VALUES(?,?,?,?,?,?,?,?)""",
            (it.source_id, it.external_id, it.url, it.title, it.body, it.published_at, iso(now), it.club_hint),
        )
        new += cur.rowcount
    return new


def _known(conn, source_id: str, external_id: str) -> bool:
    return conn.execute("SELECT 1 FROM raw_items WHERE source_id = ? AND external_id = ?",
                        (source_id, external_id)).fetchone() is not None


def add_details(conn, source, items: list[RawItem], now: datetime, max_age_days: float) -> int:
    """Für neue Meldungen die Kurzbeschreibung der Artikelseite holen (Quellen mit details: true)."""
    cap = int(source.raw.get("details_per_run", 15))
    cutoff = now - timedelta(days=max_age_days)
    done = 0
    for it in items:
        if done >= cap:
            break
        if it.body or parse_iso(it.published_at) < cutoff or _known(conn, it.source_id, it.external_id):
            continue
        try:
            meta = article.fetch(it.url)
        except Exception as exc:                    # Details sind ein Zusatz: ohne sie geht es weiter
            log.info("%s: Details nicht geladen (%s): %s", source.name, it.url, exc)
            continue
        it.body = meta.description
        done += 1
    return done


def collect_club_sitemap(conn, source, now: datetime) -> list[RawItem]:
    """Neue Artikel einer Vereinswebsite (siehe fetchers/club_sitemap.py)."""
    urls = club_sitemap.list_urls(source)
    if not urls:
        raise RuntimeError("keine Artikel-Adressen in der Sitemap gefunden (Seitenaufbau geändert?)")
    baseline_key = f"baseline:{source.id}"
    if not db.get_meta(conn, baseline_key):
        conn.executemany(
            "INSERT OR IGNORE INTO seen_urls(source_id, url, first_seen, fetched) VALUES(?,?,?,0)",
            [(source.id, u, iso(now)) for u in urls],
        )
        db.set_meta(conn, baseline_key, iso(now))
        log.info("%s: %d vorhandene Artikel als bekannt gemerkt (erster Lauf)", source.name, len(urls))
        return []
    known = {r["url"] for r in conn.execute("SELECT url FROM seen_urls WHERE source_id = ?", (source.id,))}
    new_urls = [u for u in urls if u not in known][: int(source.raw.get("max_new_per_run", 8))]
    items = []
    for u in new_urls:
        try:
            meta = article.fetch(u)
        except http_errors() as exc:
            log.info("%s: Artikel nicht geladen (%s): %s", source.name, u, exc)
            meta = None
        conn.execute("INSERT OR IGNORE INTO seen_urls(source_id, url, first_seen, fetched) VALUES(?,?,?,1)",
                     (source.id, u, iso(now)))
        if meta and meta.title:
            items.append(RawItem(source.id, u, u, meta.title, meta.description,
                                 meta.published or iso(now), source.raw.get("club")))
    return items


def http_errors():
    from .fetchers.http import Blocked
    import requests
    return (requests.RequestException, Blocked)


DEFAULT_MIN_INTERVAL = 25      # Minuten zwischen zwei Abrufen derselben Quelle (sources.yaml: min_interval_minutes)


def _too_soon(conn, source, now: datetime) -> bool:
    """Der Workflow läuft alle 10 Minuten (weil GitHub geplante Läufe oft auslässt). Damit die
    Quellen trotzdem nicht öfter als nötig abgefragt werden, hat jede einen Mindestabstand."""
    row = conn.execute("SELECT last_attempt FROM source_health WHERE source_id = ?", (source.id,)).fetchone()
    if not row or not row["last_attempt"]:
        return False
    gap = timedelta(minutes=float(source.raw.get("min_interval_minutes", DEFAULT_MIN_INTERVAL)) - 1)
    return now - parse_iso(row["last_attempt"]) < gap


def collect_sources(conn, sources, rules, now: datetime) -> None:
    max_age = float(rules.thresholds.get("max_item_age_days", 7))
    for s in sources:
        if not s.allowed or (s.type not in FETCHERS and s.type not in ("club_sitemap", "podcast")):
            continue
        if _too_soon(conn, s, now):                 # Quelle war vor Kurzem erst dran
            continue
        try:
            if s.type == "club_sitemap":
                items = collect_club_sitemap(conn, s, now)
            elif s.type == "podcast":
                items = podcast.collect(conn, s, now)
            else:
                items = FETCHERS[s.type](s)
                if s.raw.get("details"):
                    add_details(conn, s, items, now, max_age)
            new = store_items(conn, items, now, max_age)
            _health(conn, s.id, now, True, len(items), new)
            log.info("%s: %d Meldungen, %d neu", s.name, len(items), new)
        except Exception as exc:
            _health(conn, s.id, now, False, error=f"{type(exc).__name__}: {exc}")
            log.warning("%s fehlgeschlagen: %s", s.name, exc)


def store_fixtures(conn, fixtures, clubs) -> None:
    for f in fixtures:
        strict = f.competition != "Bundesliga"
        home, away = openligadb.match_club(f.home_name, clubs, strict), openligadb.match_club(f.away_name, clubs, strict)
        if strict and not (home or away):
            continue                       # Pokal-/Europapokalspiel ohne Bundesligisten: nicht speichern
        conn.execute(
            """INSERT OR REPLACE INTO fixtures(id, competition, kickoff_utc, home_club, away_club, home_name, away_name,
                                              finished, matchday, home_goals, away_goals)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (f.id, f.competition, f.kickoff_utc, home, away, f.home_name, f.away_name, int(f.finished),
             f.matchday, f.home_goals, f.away_goals),
        )


def collect_fixtures(conn, sources, clubs, now: datetime) -> None:
    for s in sources:
        if s.type != "openligadb" or not s.allowed:
            continue
        try:
            fixtures = openligadb.fetch(s)
            store_fixtures(conn, fixtures, clubs)
            extra = openligadb.fetch_extra(s)
            store_fixtures(conn, extra, clubs)
            if extra:
                log.info("OpenLigaDB: %d Pokal-/Europapokalspiele geprüft, %d mit Bundesligisten gespeichert", len(extra),
                         conn.execute("SELECT COUNT(*) FROM fixtures WHERE competition != 'Bundesliga'").fetchone()[0])
            _health(conn, s.id, now, True, len(fixtures), 0)
        except Exception as exc:
            _health(conn, s.id, now, False, error=f"{type(exc).__name__}: {exc}")
            log.warning("OpenLigaDB fehlgeschlagen: %s", exc)


# ---------------------------------------------------------------------------
# Auswerten
# ---------------------------------------------------------------------------
# Wird erhöht, wenn sich die Auswertungslogik ändert. Dann werden alle gespeicherten
# Meldungen beim nächsten Lauf neu ausgewertet (Storys werden neu aufgebaut).
PROCESSING_VERSION = "19"


def reset_processing(conn) -> int:
    """Storys verwerfen und alle gespeicherten Meldungen neu auswerten lassen.

    Rohmeldungen, Korrekturen, Fehlerprotokoll, Spieler und Spielplan bleiben erhalten.
    """
    for table in ("story_players", "story_events", "story_sources", "stories", "decisions", "pending_findings"):
        conn.execute(f"DELETE FROM {table}")
    # Sport1-Spiegeladresse (wp.sport1.de): doppelte Rohmeldungen entfernen, Rest umschreiben
    www, wp = "https://www.sport1.de/", "https://wp.sport1.de/"
    conn.execute(
        """DELETE FROM raw_items WHERE url LIKE ? AND
           (source_id, replace(external_id, ?, ?)) IN (SELECT source_id, external_id FROM raw_items)""",
        (wp + "%", wp, www),
    )
    conn.execute(
        "UPDATE raw_items SET url = replace(url, ?, ?), external_id = replace(external_id, ?, ?) WHERE url LIKE ?",
        (wp, www, wp, www, wp + "%"),
    )
    return conn.execute("UPDATE raw_items SET processed = 0").rowcount


def _is_squad_list(findings, rules) -> bool:
    if not findings:
        return False
    f = findings[0]
    if f.status != "kader" or f.negated or f.speculative or not f.player_id:
        return False
    return len(findings) >= int(rules.thresholds.get("kader_list_min_players", 3))


def _apply_squads(conn, item, findings, rules, now, decision_list):
    """Kaderliste -> eine Vereinskarte pro Verein. Gibt die Befunde zurück, die
    trotzdem eine eigene Karte bekommen (Rückkehrer, Spieler fremder Vereine)."""
    min_players = int(rules.thresholds.get("kader_list_min_players", 3))
    by_club: dict[str, list] = {}
    for f in findings:
        by_club.setdefault(f.club_id, []).append(f)
    single = []
    for club_id, group in by_club.items():
        if len(group) < min_players:
            single.extend(group)
            continue
        ids = [f.player_id for f in group]
        returning = {p for p in ids if stories.is_returning(conn, p, rules)}
        decision_list.append(stories.apply_squad(conn, item, club_id, ids, returning, rules, now))
        single.extend(f for f in group if f.player_id in returning)
    return single


KI_MAX_AGE = timedelta(days=3)


def _ki_candidates(rows, index, rules, allowed, now, podcast_ids=frozenset()):
    """Meldungen, die die KI prüfen soll (neueste zuerst):
    1. Vorrang: Regeln finden etwas oder sind unsicher.
    2. Danach: ein Bundesliga-Spieler wird erwähnt, aber kein Stichwort passt
       ("Makengo ist wieder auf dem Trainingsplatz", "Jaquez ersetzt Chabot").
    Ausgenommen: echte Aufstellungen (Startelf-Listen) und Kaderlisten – die werten die Regeln aus."""
    first, second, rule_sets = [], [], {}
    for item in rows:
        if item["source_id"] not in allowed or parse_iso(item["published_at"]) < now - KI_MAX_AGE:
            continue
        if lineup.detect(item["title"], item["body"], index, rules, item["club_hint"]):
            continue
        a = analyze(item["title"], item["body"], index, rules, item["club_hint"])
        if a.decision == "relevant" and _is_squad_list(a.findings, rules):
            continue
        if a.decision in ("relevant", "unklar"):
            first.append(item)
            rule_sets[item["id"]] = {(f.player_id, f.status) for f in a.findings if f.player_id}
        elif item["source_id"] in podcast_ids:
            continue                       # Podcast-Abschnitte nur mit Stichwort (sonst KI-Kontingent weg)
        elif any(m.ref for m in index.find_players(f"{item['title']}\n{item['body'] or ''}")):
            second.append(item)
            rule_sets[item["id"]] = set()
    newest = lambda it: it["published_at"]
    return sorted(first, key=newest, reverse=True) + sorted(second, key=newest, reverse=True), rule_sets


# Positive Trainings-Stände erkennen die Regeln zuverlässig, die KI übersieht sie manchmal (Grüll, 02.12.2026)
RULE_SAFETY_STATUSES = {"mannschaftstraining", "lauftraining", "reha"}


def _ki_findings(result: list[dict], item, index: Index, rules, rule_findings=(), conn=None) -> list[Finding]:
    """KI-Befunde als Finding (Label/Detailzeile wie gewohnt aus den Sätzen des Spielers) – mit Sicherheitsnetz:
    - Ausschlussregeln (status ignore_if, z. B. Auswechslung ist kein Transfer) gelten auch für die KI.
    - "Fällt aus" ohne Verletzungshinweis bei einem gesperrten Spieler: nur die Sperre (Kimmich, 02.12.2026).
    - Trainings-/Reha-Befunde der Regeln bleiben, wenn die KI zu diesem Spieler nichts sagt."""
    text = f"{item['title']}\n{item['body'] or ''}"
    out = []
    for r in result:
        p = index.players.get(r["player_id"])
        st = rules.status(r["status"])
        if not p or not st:
            continue
        part = extract_mod._player_sentences(text, p, index) or text
        if any(rx.search(part) for rx in st.ignore):
            continue
        if st.key == "ausfall" and conn is not None and conn.execute(
                "SELECT 1 FROM stories WHERE player_id = ? AND status = 'sperre' AND archived = 0 AND closed = 0",
                (p.id,)).fetchone() and not re.search(r"verletz|injur|prellung|riss|zerrung|krank", part, re.I):
            continue
        f = Finding(st.key, st.category, p.id, p.club_id, negated=bool(r.get("verneint")),
                    speculative=bool(r.get("vermutung")), reasons=["KI-Auswertung"])
        extract_mod._add_details(f, part, index, rules)
        out.append(f)
    said = {r["player_id"] for r in result}
    for f in rule_findings:
        if f.player_id and f.status in RULE_SAFETY_STATUSES and f.player_id not in said:
            f.reasons = list(f.reasons) + ["Regel (KI schwieg)"]
            out.append(f)
    return out


def process(conn, index: Index, rules, sources, now: datetime, corrections: list[dict] | None = None,
            examples_path: Path | None = None, ki_calls: bool = True) -> dict[str, int]:
    allowed = {s.id for s in sources if s.allowed}
    low_trust = {s.id for s in sources if s.low_trust}
    counts: dict[str, int] = {}
    rows = conn.execute("SELECT * FROM raw_items WHERE processed = 0 ORDER BY published_at, id").fetchall()
    ki_active = llm.is_active(rules)
    if ki_active and ki_calls:                     # KI vorab prüfen lassen (gebündelt, Ergebnis gespeichert)
        cands, rule_sets = _ki_candidates(rows, index, rules, allowed, now,
                                          {s.id for s in sources if s.type == "podcast"})
        try:
            n = llm.ensure_reviews(conn, cands, rule_sets, index, rules, corrections or [],
                                   examples_path or config.ROOT / "config" / "ki_beispiele.yaml", now,
                                   os.environ.get("GROQ_API_KEY", ""))
        except Exception as exc:                   # KI darf den Feed nie stoppen: dann Regeln
            log.warning("KI-Auswertung fehlgeschlagen: %s", str(exc)[:160])
            n = 0
        counts["ki_geprueft"] = n
    for item in rows:
        low = item["source_id"] in low_trust
        if item["source_id"] not in allowed:
            stories.log_skip(conn, item, "gesperrte_quelle", "Quelle ist nicht freigegeben", now)
            decision_list = ["gesperrte_quelle"]
        elif (lineup.is_lineup_text(item["title"], item["body"], rules)
              and lineup.other_competition(item["title"], item["body"], rules)):
            stories.log_skip(conn, item, "irrelevant", "Aufstellung für Spiel ohne Kickbase-Punkte (Pokal, Test …)", now)
            decision_list = ["irrelevant"]
        elif low and lineup.detect(item["title"], item["body"], index, rules, item["club_hint"]):
            stories.log_skip(conn, item, "irrelevant", "Startelf nur aus vertrauenswürdigen Quellen", now)
            decision_list = ["irrelevant"]
        elif (lu := lineup.detect(item["title"], item["body"], index, rules, item["club_hint"])):
            returning = {p for p in lu.player_ids if stories.is_returning(conn, p, rules)}
            decision_list = [stories.apply_squad(conn, item, lu.club_id, lu.player_ids, returning, rules, now,
                                                 kind=stories.LINEUP_STATUS)]
            for pid in returning:                  # Rückkehrer in der Startelf: eigene ↑-Karte
                f = Finding("kader", "verfuegbarkeit", pid, lu.club_id,
                            reasons=["steht in der Startelf (Rückkehr)"])
                decision_list.append(stories.apply(conn, item, f, rules, index.players[pid].name, now))
        elif (ki_active and (ki := llm.cached(conn, item["id"])) is not None
              and not _is_squad_list((ra := analyze(item["title"], item["body"], index, rules,
                                                    item["club_hint"])).findings, rules)):
            rule_f = ra.findings if ra.decision == "relevant" else []
            findings = _ki_findings(ki, item, index, rules, rule_f, conn)     # KI entscheidet (Modus aktiv)
            if not findings:
                stories.log_skip(conn, item, "irrelevant", "KI: keine neue Fantasy-relevante Info", now)
                decision_list = ["irrelevant"]
            else:
                decision_list = []
                for f in findings:
                    who = index.players[f.player_id].name
                    if low:
                        decision_list.append(stories.apply_unconfirmed(conn, item, f, rules, who, now))
                    else:
                        decision_list.append(stories.apply(conn, item, f, rules, who, now))
                        stories.attach_pending(conn, f, now)
        else:
            a = analyze(item["title"], item["body"], index, rules, item["club_hint"])
            if a.decision != "relevant":
                stories.log_skip(conn, item, a.decision, a.reason, now)
                decision_list = [a.decision]
            else:
                decision_list = []
                findings = a.findings
                if _is_squad_list(findings, rules):
                    if lineup.other_competition(item["title"], item["body"], rules):
                        findings = []
                        stories.log_skip(conn, item, "irrelevant", "Kader für Spiel ohne Kickbase-Punkte", now)
                        decision_list.append("irrelevant")
                    elif low:                        # Kaderlisten nur aus vertrauenswürdigen Quellen
                        findings = []
                        stories.log_skip(conn, item, "irrelevant", "Kaderliste nur aus vertrauenswürdigen Quellen", now)
                        decision_list.append("irrelevant")
                    else:
                        findings = _apply_squads(conn, item, findings, rules, now, decision_list)
                for f in findings:
                    who = index.players[f.player_id].name if f.player_id else "trainer"
                    if low:
                        decision_list.append(stories.apply_unconfirmed(conn, item, f, rules, who, now))
                    else:
                        decision_list.append(stories.apply(conn, item, f, rules, who, now))
                        stories.attach_pending(conn, f, now)
        conn.execute("UPDATE raw_items SET processed = 1 WHERE id = ?", (item["id"],))
        for d in decision_list:
            counts[d] = counts.get(d, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Gesamtlauf
# ---------------------------------------------------------------------------
def run(db_path: Path, out_dir: Path, fetch: bool = True, now: datetime | None = None,
        demo: bool = False) -> dict:
    now = now or now_utc()
    clubs = config.load_clubs()
    sources = config.load_sources()
    rules = config.load_rules()
    conn = db.connect(db_path)
    try:
        if fetch:
            refresh_players(conn, clubs, now)
        players = load_players(conn)
        index = Index(clubs, players)

        if fetch:
            collect_sources(conn, sources, rules, now)
            collect_fixtures(conn, sources, clubs, now)

        if db.get_meta(conn, "processing_version") != PROCESSING_VERSION:
            n = reset_processing(conn)
            db.set_meta(conn, "processing_version", PROCESSING_VERSION)
            log.info("Auswertung geändert (Version %s): %d Meldungen werden neu ausgewertet",
                     PROCESSING_VERSION, n)

        corr_entries = config.load_corrections()
        examples = config.ROOT / "config" / "ki_beispiele.yaml"
        if llm.is_active(rules):
            llm.check_prompt_version(conn)
        counts = process(conn, index, rules, sources, now, corr_entries, examples)
        if llm.is_active(rules):
            # Nachprüfung: Meldungen der letzten Tage, die die KI (Kontingent) noch nicht gesehen hat.
            # Weicht die KI ab, wird alles neu aufgebaut – mit gespeicherten KI-Ergebnissen, ohne neue Anfragen.
            left = llm.settings(rules)["max_pro_lauf"] - counts.get("ki_geprueft", 0)
            backlog = conn.execute(
                "SELECT * FROM raw_items WHERE processed = 1 AND published_at >= ? AND id NOT IN "
                "(SELECT item_id FROM llm_reviews)", (iso(now - KI_MAX_AGE),)).fetchall()
            cands, rule_sets = _ki_candidates(backlog, index, rules, {s.id for s in sources if s.allowed}, now,
                                              {s.id for s in sources if s.type == "podcast"})
            try:
                n = llm.ensure_reviews(conn, cands, rule_sets, index, rules, corr_entries, examples, now,
                                       os.environ.get("GROQ_API_KEY", ""), limit=max(0, left)) if left > 0 else 0
            except Exception as exc:               # KI darf den Feed nie stoppen
                log.warning("KI-Nachprüfung fehlgeschlagen: %s", str(exc)[:160])
                n = 0
            changed = conn.execute(
                f"SELECT COUNT(*) FROM llm_reviews WHERE agree = 0 AND item_id IN ({','.join('?' * len(cands))})",
                [c["id"] for c in cands]).fetchone()[0] if n else 0
            if changed:
                reset_processing(conn)
                counts = process(conn, index, rules, sources, now, corr_entries, examples, ki_calls=False)
                log.info("KI-Nachprüfung: %d Meldungen, %d mit anderer Einschätzung -> Feed neu aufgebaut", n, changed)
            counts["ki_nachgeprueft"] = n
        archived = stories.archive_old(conn, rules, now)
        ki = llm.review(conn, index, rules, corr_entries, config.ROOT / "config" / "ki_beispiele.yaml", now) \
            if fetch else {"ki": "nur Bau"}
        ov = corrections.load(conn, corr_entries, now)
        for p in ov.problems:
            log.warning(p)
        names = {p.id: p.name for p in players}
        page = site.build(conn, clubs, sources, rules, ov, names, now, out_dir, demo=demo)
        db.set_meta(conn, "last_run", iso(now))
        conn.commit()
        summary = {"entscheidungen": counts, "archiviert": archived, "spieler": len(players), "ki": ki,
                   "korrektur_probleme": ov.problems, "seite": str(page)}
        log.info("Fertig: %s", summary)
        return summary
    finally:
        conn.close()
