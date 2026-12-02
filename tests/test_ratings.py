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


def test_midweek_game_costs_a_little(conn, clubs):
    for i, (h, a, hg, ag) in enumerate([("fcb", "bvb", 1, 1), ("bvb", "fcb", 1, 1)]):
        add(conn, f"p{i}", f"2026-11-0{i + 1}T14:30:00Z", h, a, hg, ag)
    add(conn, "n1", "2026-12-06T14:30:00Z", "fcb", "bvb")
    base = {t["club_id"]: t for t in ratings.team_ratings(conn, clubs, NOW)}["fcb"]["rating"]
    conn.execute("INSERT INTO fixtures(id, competition, kickoff_utc, home_club, away_club, home_name, away_name, finished) "
                 "VALUES('cl1','Champions League','2026-12-03T20:00:00Z','fcb',NULL,'FC Bayern München','X',0)")
    t = {t["club_id"]: t for t in ratings.team_ratings(conn, clubs, NOW)}["fcb"]
    assert t["next"][0]["own_tired"] and t["rating"] < base


def test_home_away_split_and_weights(conn, clubs):
    # BVB zu Hause stark, auswärts schwach
    games = [("bvb", "sve", 3, 0), ("sve", "bvb", 2, 0), ("bvb", "fcb", 2, 1), ("fcb", "bvb", 3, 0)]
    for i, (h, a, hg, ag) in enumerate(games):
        add(conn, f"p{i}", f"2026-11-0{i + 1}T14:30:00Z", h, a, hg, ag)
    st = ratings.standings(conn, [c.id for c in clubs])
    assert st["bvb"].strength_at(True) > st["bvb"].strength_at(False)
    add(conn, "n1", "2026-12-05T14:30:00Z", "fcb", "sve")
    add(conn, "n2", "2026-12-12T14:30:00Z", "fcb", "bvb")
    t = {t["club_id"]: t for t in ratings.team_ratings(conn, clubs, NOW)}["fcb"]
    assert [g["weight"] for g in t["next"]] == [62, 38]          # 50/30 auf 100 % umgerechnet


def test_strict_cup_matching(clubs):
    from kickfeed.fetchers.openligadb import match_club
    assert match_club("Eintracht Braunschweig", clubs, strict=True) is None
    assert match_club("Union Saint-Gilloise", clubs, strict=True) is None
    assert match_club("Borussia Dortmund", clubs, strict=True) == "bvb"
    assert match_club("FC Bayern München", clubs, strict=True) == "fcb"
