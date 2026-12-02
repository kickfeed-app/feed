"""Spielplan-Check: Tabelle, Form, Rating der nächsten drei Spiele."""

from datetime import datetime, timezone

from kickfeed import ratings
from kickfeed.fetchers.openligadb import final_score, parse

NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)


def add(conn, fid, when, home, away, hg=None, ag=None, md=1):
    conn.execute(
        "INSERT INTO fixtures(id, competition, kickoff_utc, home_club, away_club, home_name, away_name, finished, "
        "matchday, home_goals, away_goals) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (fid, "Bundesliga", when, home, away, home, away, int(hg is not None), md, hg, ag))


def test_final_score_prefers_end_result():
    m = {"matchIsFinished": True, "matchResults": [
        {"resultTypeID": 1, "resultOrderID": 1, "pointsTeam1": 1, "pointsTeam2": 0},
        {"resultTypeID": 2, "resultOrderID": 2, "pointsTeam1": 3, "pointsTeam2": 1}]}
    assert final_score(m) == (3, 1)
    assert final_score({"matchIsFinished": False, "matchResults": []}) == (None, None)
    f = parse([{"matchID": 7, "matchDateTimeUTC": "2026-11-29T14:30:00Z", "team1": {"teamName": "A"},
                "team2": {"teamName": "B"}, "group": {"groupOrderID": 12}, **m}], "Bundesliga")[0]
    assert (f.matchday, f.home_goals, f.away_goals) == (12, 3, 1)


def test_standings_and_form(conn, clubs):
    add(conn, "1", "2026-11-01T14:30:00Z", "fcb", "bvb", 2, 0)
    add(conn, "2", "2026-11-08T14:30:00Z", "bvb", "fcb", 1, 1)
    st = ratings.standings(conn, [c.id for c in clubs])
    assert st["fcb"].points == 4 and st["fcb"].results == ["S", "U"] and st["fcb"].rank == 1
    assert st["bvb"].points == 1 and st["bvb"].diff == -2
    assert st["fcb"].strength > st["bvb"].strength
    assert st["sve"].strength == 0.5          # noch kein Spiel


def test_easy_schedule_rates_higher(conn, clubs):
    # Bayern stark, Elversberg schwach, BVB mittel
    for i, (h, a, hg, ag) in enumerate([("fcb", "sve", 4, 0), ("bvb", "sve", 2, 0), ("fcb", "bvb", 1, 1),
                                         ("sve", "fcb", 0, 3), ("sve", "bvb", 1, 1)]):
        add(conn, f"p{i}", f"2026-11-0{i + 1}T14:30:00Z", h, a, hg, ag)
    add(conn, "n1", "2026-12-05T14:30:00Z", "fcb", "sve")
    add(conn, "n2", "2026-12-12T14:30:00Z", "bvb", "fcb")
    teams = {t["club_id"]: t for t in ratings.team_ratings(conn, clubs, NOW)}
    assert teams["fcb"]["rating"] > teams["sve"]["rating"]
    assert len(teams["fcb"]["next"]) == 2 and teams["fcb"]["next"][0]["home"]
    assert teams["fcb"]["next"][0]["rating"] > teams["fcb"]["next"][1]["rating"]   # Heim gegen schwach > auswärts
    assert 1 <= teams["sve"]["rating"] <= 10
    assert "fcu" not in teams                  # ohne kommende Spiele nicht in der Liste
    assert ratings.level(8) == "gut" and ratings.level(3) == "schwer" and ratings.level(5.5) == "mittel"
