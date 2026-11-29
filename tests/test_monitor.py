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
