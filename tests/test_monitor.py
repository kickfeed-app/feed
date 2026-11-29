"""Überwachung: Issue bei Ausfall öffnen, bei Erholung schließen, nicht doppelt anlegen."""

from kickfeed import monitor


class FakeGH:
    def __init__(self, issues=None):
        self.issues = issues or []
        self.created, self.closed = [], []

    def open_issues(self):
        return self.issues

    def create(self, title, body):
        self.created.append(title)

    def close(self, number, comment):
        self.closed.append(number)


def h(name, ok):
    return {"name": name, "ok": ok, "last_ok": "vor 3 Tagen", "error": "Timeout"}


def test_opens_issue_for_failed_source():
    gh = FakeGH()
    r = monitor.sync([h("Sport1", True), h("Mainz 05 (Website)", False)], gh)
    assert gh.created == [monitor.TITLE_PREFIX + "Mainz 05 (Website)"] and r["geöffnet"] == ["Mainz 05 (Website)"]


def test_no_duplicate_and_closes_when_back():
    gh = FakeGH([{"title": monitor.TITLE_PREFIX + "Sport1", "number": 7},
                 {"title": monitor.TITLE_PREFIX + "Mainz 05 (Website)", "number": 8}])
    monitor.sync([h("Sport1", True), h("Mainz 05 (Website)", False)], gh)
    assert gh.created == [] and gh.closed == [7]


def test_without_token_does_nothing(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert monitor.run(tmp_path / "x.db") == {}


def test_new_source_warns_only_after_grace_period(tmp_path):
    from datetime import timedelta
    from kickfeed import config, db, site
    from kickfeed.pipeline import _health
    from .conftest import NOW
    conn = db.connect(tmp_path / "h.db")
    _health(conn, "web_hsv", NOW, False, error="Timeout")
    rules = config.load_rules()
    hsv = [h for h in site.health(conn, config.load_sources(), rules, NOW) if h["name"].startswith("Hamburger")][0]
    assert hsv["ok"]
    _health(conn, "web_hsv", NOW + timedelta(hours=50), False, error="Timeout")
    later = [h for h in site.health(conn, config.load_sources(), rules, NOW + timedelta(hours=50))
             if h["name"].startswith("Hamburger")][0]
    assert not later["ok"]


def test_backup_failure_and_recovery():
    from datetime import datetime, timezone
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    gh = FakeGH()
    gh.open_issues = lambda label=None: []
    gh.create = lambda title, body, label=None: gh.created.append(title)
    r = monitor.backup_sync(False, None, now, gh)
    assert gh.created == [monitor.BACKUP_FAILED]
    gh2 = FakeGH()
    gh2.open_issues = lambda label=None: [{"title": monitor.BACKUP_FAILED, "number": 5}]
    monitor.backup_sync(True, None, now, gh2)
    assert gh2.closed == [5]


def test_token_expiry_warning_14_days_ahead():
    from datetime import datetime, timedelta, timezone
    now = datetime(2027, 11, 20, tzinfo=timezone.utc)
    gh = FakeGH()
    gh.open_issues = lambda label=None: []
    gh.create = lambda title, body, label=None: gh.created.append((title, body))
    monitor.backup_sync(True, datetime(2027, 11, 30, tzinfo=timezone.utc), now, gh)
    assert gh.created and gh.created[0][0] == monitor.TOKEN_EXPIRING and "30.11.2027" in gh.created[0][1]
    gh2 = FakeGH()
    gh2.open_issues = lambda label=None: []
    gh2.create = lambda title, body, label=None: gh2.created.append(title)
    monitor.backup_sync(True, now + timedelta(days=200), now, gh2)
    assert gh2.created == []
