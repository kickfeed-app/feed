"""KI-Auswertung: Prompt, Abbildung der Antwort, Schattenmodus ohne Einfluss auf den Feed."""

import json

from kickfeed import config, llm
from kickfeed.fetchers import RawItem
from kickfeed.pipeline import process, store_items

from .conftest import NOW, hours_ago


def _setup(conn, index, rules):
    store_items(conn, [RawItem("sport1", "k1", "https://www.sport1.de/k1", "Wir wechseln: Tom Keller kommt für Lukas Brandt",
                               "", hours_ago(2)),
                       RawItem("sport1", "k2", "https://www.sport1.de/k2", "Tom Keller fällt mit Muskelfaserriss aus",
                               "", hours_ago(1))], NOW, 30)
    process(conn, index, rules, config.load_sources(), NOW)


def test_off_without_key(conn, index, rules, tmp_path):
    assert llm.review(conn, index, rules, [], tmp_path / "x.yaml", NOW, key="")["ki"] == "kein Schlüssel"


def test_prompt_contains_examples_and_corrections(rules):
    ex = llm.load_examples(config.ROOT / "config" / "ki_beispiele.yaml")
    msgs = llm.build_prompt([{"id": 1, "title": "T", "body": "B"}], rules, ex,
                            [{"text": "Alte Meldung", "korrektur": "symbol: →", "grund": "schon bekannt"}])
    assert "Wir wechseln" in msgs[0]["content"] and "Andis Korrektur: symbol: →" in msgs[0]["content"]
    assert "[id 1] T" in msgs[1]["content"]


def test_shadow_review_stores_and_compares(conn, index, rules, tmp_path, monkeypatch):
    _setup(conn, index, rules)
    items = {r["title"]: r["id"] for r in conn.execute("SELECT id, title FROM raw_items")}
    fall = items["Tom Keller fällt mit Muskelfaserriss aus"]
    answer = {"ergebnisse": [{"id": fall, "befunde": [{"spieler": "Tom Keller", "status": "verletzt"}]}]}
    monkeypatch.setattr(llm, "call", lambda msgs, model, key, effort="low": answer)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    rules.ki["modus"] = "schatten"
    before = conn.execute("SELECT COUNT(*) FROM stories").fetchone()[0]
    res = llm.review(conn, index, rules, [], tmp_path / "x.yaml", NOW, key="test")
    assert res["geprueft"] >= 1
    assert conn.execute("SELECT COUNT(*) FROM stories").fetchone()[0] == before      # Feed unverändert
    stored = json.loads(conn.execute("SELECT result FROM llm_reviews WHERE item_id = ?", (fall,)).fetchone()[0])
    assert stored[0]["status"] == "verletzt"
    d = llm.disagreements(conn, NOW, rules=rules)
    assert any("Verletzt" in x["ki"] and "Fällt aus" in x["regeln"] for x in d["uneinig"])


def test_unknown_status_and_player_are_dropped(index, rules):
    item = {"club_hint": None}
    out = llm.map_findings({"befunde": [{"spieler": "Niemand Unbekannt", "status": "ausfall"},
                                        {"spieler": "Tom Keller", "status": "erfunden"},
                                        {"spieler": "Tom Keller", "status": "keiner"}]}, item, index, rules)
    assert out == []


def test_call_retries_once_on_rate_limit(monkeypatch):
    import requests
    calls = []

    class Resp:
        def json(self):
            return {"choices": [{"message": {"content": '{"ergebnisse": []}'}}]}

    def fake_post(url, json, headers):
        calls.append(json)
        if len(calls) == 1:
            r = requests.Response()
            r.status_code = 429
            r.headers["retry-after"] = "1"
            raise requests.HTTPError(response=r)
        return Resp()

    monkeypatch.setattr(llm.http, "post", fake_post)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    assert llm.call([], "openai/gpt-oss-120b", "k") == {"ergebnisse": []}
    assert len(calls) == 2 and calls[0]["reasoning_effort"] == "low"


def test_active_mode_ki_decides_and_is_cached(conn, index, rules, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    rules.ki["modus"] = "aktiv"
    store_items(conn, [RawItem("sport1", "a1", "https://www.sport1.de/a1", "Tom Keller fällt mit Muskelfaserriss aus",
                               "", hours_ago(2)),
                       RawItem("sport1", "a2", "https://www.sport1.de/a2", "Lukas Brandt fällt aus, sagt der Experte",
                               "", hours_ago(1))], NOW, 30)
    ids = {r["external_id"]: r["id"] for r in conn.execute("SELECT id, external_id FROM raw_items")}
    calls = []

    def fake(msgs, model, key, effort="low"):
        calls.append(1)
        return {"ergebnisse": [{"id": ids["a1"], "befunde": [{"spieler": "Tom Keller", "status": "verletzt"}]},
                               {"id": ids["a2"], "befunde": []}]}

    monkeypatch.setattr(llm, "call", fake)
    counts = process(conn, index, rules, config.load_sources(), NOW)
    assert counts["ki_geprueft"] == 2 and len(calls) == 1
    rows = conn.execute("SELECT player_id, status FROM stories").fetchall()
    assert [(r["status"]) for r in rows] == ["verletzt"]                    # KI statt Regel ("ausfall")
    # Neuauswertung nutzt das gespeicherte Ergebnis, keine neue Anfrage
    conn.execute("UPDATE raw_items SET processed = 0")
    for t in ("story_players", "story_events", "story_sources", "stories", "decisions"):
        conn.execute(f"DELETE FROM {t}")
    process(conn, index, rules, config.load_sources(), NOW)
    assert len(calls) == 1
    d = llm.disagreements(conn, NOW, rules=rules)
    assert d["geprueft"] == 2 and d["einig"] == 0           # Abgleich gegen das gespeicherte Regel-Ergebnis


def test_prompt_version_change_clears_reviews(conn):
    from kickfeed import db
    conn.execute("INSERT INTO llm_reviews(item_id, model, result, agree, created_at) VALUES(1,'m','[]',1,'2026-12-01')")
    db.set_meta(conn, "ki_prompt_version", "alt")
    llm.check_prompt_version(conn)
    assert conn.execute("SELECT COUNT(*) FROM llm_reviews").fetchone()[0] == 0
    assert db.get_meta(conn, "ki_prompt_version") == llm.PROMPT_VERSION


def test_parse_results_is_robust():
    assert llm.parse_results({"ergebnisse": [{"id": 3, "befunde": []}]}) == {3: {"id": 3, "befunde": []}}
    assert llm.parse_results([{"id": "4", "befunde": []}]) == {4: {"id": "4", "befunde": []}}
    assert llm.parse_results("Unsinn") == {} and llm.parse_results({"ergebnisse": ["x", 5]}) == {}


def test_candidates_include_player_mentions_without_keyword(conn, index, rules):
    from kickfeed.pipeline import _ki_candidates
    store_items(conn, [RawItem("sport1", "c1", "https://www.sport1.de/c1", "Tom Keller ist wieder auf dem Trainingsplatz",
                               "", hours_ago(3)),
                       RawItem("sport1", "c2", "https://www.sport1.de/c2", "Tom Keller fällt mit Muskelfaserriss aus",
                               "", hours_ago(5)),
                       RawItem("sport1", "c3", "https://www.sport1.de/c3", "Das Wetter in München", "", hours_ago(1))],
                NOW, 30)
    rows = conn.execute("SELECT * FROM raw_items").fetchall()
    cands, sets = _ki_candidates(rows, index, rules, {"sport1"}, NOW)
    titles = [c["title"] for c in cands]
    assert titles == ["Tom Keller fällt mit Muskelfaserriss aus", "Tom Keller ist wieder auf dem Trainingsplatz"]


def test_ki_safety_net(conn, index, rules):
    from kickfeed.pipeline import _ki_findings
    from kickfeed.extract import analyze
    keller = [p for p in index.players.values() if p.name == "Tom Keller"][0]
    # 1) Auswechslung: KI sagt Transfer -> Ausschlussregel greift
    item = {"title": "Trainer wechselt zum ersten Mal: ⬅️ Tom Keller ➡️ Lukas Brandt (64.)", "body": ""}
    assert _ki_findings([{"player_id": keller.id, "status": "transfer"}], item, index, rules) == []
    # 2) Training: KI schweigt, Regel findet Mannschaftstraining -> Regel bleibt
    item = {"title": "Tom Keller absolviert wieder Teile des Mannschaftstrainings", "body": ""}
    a = analyze(item["title"], "", index, rules, None)
    out = _ki_findings([], item, index, rules, a.findings)
    assert [f.status for f in out] == ["mannschaftstraining"]


def test_correction_without_learning_is_skipped(conn):
    from kickfeed import llm
    conn.execute("INSERT INTO raw_items(id, source_id, external_id, url, title, body, published_at, fetched_at) "
                 "VALUES(1,'s','e','u','Bayern führt Gespräche über X','', '2026-12-03T10:00:00Z','2026-12-03T10:00:00Z')")
    corr = [{"story": "a", "falsch": "anzeige", "richtig": "Startelfchancen", "meldung_id": 1, "lernen": "nein"},
            {"story": "b", "falsch": "anzeige", "richtig": "Transfergerücht", "meldung_id": 1}]
    ex = llm.correction_examples(conn, corr, 10)
    assert [e["korrektur"] for e in ex] == ["anzeige: Transfergerücht"]
