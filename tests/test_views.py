"""Loader and view tests on made-up data, in separate schemas. Needs the database, no download."""

import http.client
import io

import pytest
from sqlalchemy import text

from metres import load
from metres.__main__ import main

TEST_SCHEMA = "test_load"


def event(index, kind, **extra):
    return {
        "index": index,
        "period": 1,
        "timestamp": "00:00:01.500",
        "possession": 1,
        "possession_team": {"id": 1},
        "team": {"id": 1},
        "type": {"name": kind},
        "player": {"id": 7},
        "position": {"name": "Center Midfield"},
        **extra,
    }


FILES = {
    "matches/900/1.json": [
        {
            "match_id": 1,
            "match_week": 3,
            "home_team": {"home_team_id": 1, "home_team_name": "Reds"},
            "away_team": {"away_team_id": 2, "away_team_name": "Blues"},
            "home_score": 2,
            "away_score": 0,
        }
    ],
    "events/1.json": [
        event(
            1,
            "Pass",
            location=[120, 80],
            under_pressure=True,
            **{"pass": {"end_location": [60, 40]}},
        ),
        event(
            2, "Ball Receipt*", location=[60, 40], ball_receipt={"outcome": {"name": "Incomplete"}}
        ),
        event(
            3,
            "Shot",
            period=2,
            timestamp="00:00:00.250",
            location=[108, 40],
            position={"name": "Left Center Midfield"},
            shot={
                "end_location": [120, 40, 1.2],
                "statsbomb_xg": 0.25,
                "outcome": {"name": "Saved"},
                "type": {"name": "Open Play"},
            },
        ),
    ],
    "lineups/1.json": [
        {
            "team_id": 1,
            "team_name": "Reds",
            "lineup": [
                {"player_id": 7, "player_name": "Full Legal Name", "player_nickname": "Nick"},
                {"player_id": 8, "player_name": "Plain Name", "player_nickname": None},
            ],
        },
    ],
}


@pytest.fixture
def engine():
    admin = load.connect(wait=5)
    with admin.begin() as conn:
        conn.execute(text(f"drop schema if exists {TEST_SCHEMA} cascade"))
        conn.execute(text(f"create schema {TEST_SCHEMA}"))
    engine = load.connect(connect_args={"options": f"-csearch_path={TEST_SCHEMA}"})
    yield engine
    engine.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"drop schema {TEST_SCHEMA} cascade"))
    admin.dispose()


@pytest.fixture
def made_up_league(tmp_path, monkeypatch):
    leagues = tmp_path / "leagues.toml"
    leagues.write_text(
        '[made-up]\nname = "Made-up"\ncompetition_id = 900\nseason_id = 1\n', encoding="utf-8"
    )
    monkeypatch.setattr(load, "LEAGUES_FILE", leagues)
    monkeypatch.setattr(load, "fetch", FILES.__getitem__)
    monkeypatch.setattr(load, "RESULTS_DIR", tmp_path)


def rows(engine, query):
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(query))]


def test_new_league_loads_without_code_change(engine, made_up_league):
    assert load.run("made-up", engine).startswith("Loaded 1 new matches (3 events)")
    assert load.run(None, engine).startswith("Loaded 0 new matches (0 events)")
    assert rows(engine, "select match_id, match_week, league from matches") == [(1, 3, "made-up")]
    assert rows(engine, "select count(*) from events") == [(3,)]
    assert rows(engine, "select team_name from teams") == [("Reds",)]


def test_a_partly_failed_load_still_refreshes_the_derived_data(engine, made_up_league, monkeypatch):
    load.run("made-up", engine)  # creates the derived data for match 1
    with engine.begin() as conn:
        conn.execute(text("delete from events"))
        conn.execute(text("delete from matches"))
        conn.execute(text("refresh materialized view touches"))
    files = dict(FILES)
    good = files["matches/900/1.json"][0]
    files["matches/900/1.json"] = [good, {**good, "match_id": 2}]

    def fetch(path):
        if path == "events/2.json":
            raise load.LoadError("Download failed for events/2.json")
        return files[path]

    monkeypatch.setattr(load, "fetch", fetch)
    with pytest.raises(load.LoadError, match="1 of 2 matches not loaded"):
        load.run("made-up", engine)
    assert rows(engine, "select match_id from matches") == [(1,)]
    assert rows(engine, "select count(*) from touches") == [(2,)]


def test_a_cut_off_download_is_retried(monkeypatch):
    bodies = [http.client.IncompleteRead(b"[1,"), b"[1, 2]"]

    class Response(io.BytesIO):
        headers: dict = {}

        def read(self):
            body = bodies.pop(0)
            if isinstance(body, Exception):
                raise body
            return body

    monkeypatch.setattr(load.urllib.request, "urlopen", lambda *a, **k: Response())
    monkeypatch.setattr(load.time, "sleep", lambda _: None)
    assert load.fetch("events/1.json") == [1, 2]
    assert not bodies


def test_final_table_breaks_ties_head_to_head():
    def match(home, away, home_score, away_score):
        return {
            "home_team": {"home_team_id": home, "home_team_name": f"T{home}"},
            "away_team": {"away_team_id": away, "away_team_name": f"T{away}"},
            "home_score": home_score,
            "away_score": away_score,
        }

    # 1 and 2 both have 3 points; 2 has far more goals, but 1 won their match
    table = load.final_table([match(1, 2, 1, 0), match(2, 3, 9, 0)])
    assert [(row["team_id"], row["points"]) for row in table] == [(1, 3), (2, 3), (3, 0)]


def test_source_traps(engine, made_up_league):
    load.run("made-up", engine)
    passed, receipt, shot = rows(
        engine,
        "select period, ts::float, position, x, y, end_x, end_y, under_pressure, outcome, "
        "xg, shot_type from events order by idx",
    )
    # 120 x 80 grid becomes 105 x 68 m, start and end points
    assert passed[3:7] == (105, 68, 52.5, 34)
    assert passed[7] is True
    assert passed[8] is None  # completed pass: no outcome
    assert receipt[8] == "Incomplete"  # failed reception keeps its outcome
    assert (shot[0], shot[1]) == (2, 0.25)  # the clock restarts in every period
    assert shot[2] == "Left Center Midfield"  # position is per event
    assert shot[5:7] == (105, 34)
    assert shot[8:] == ("Saved", 0.25, "Open Play")
    # nickname, else full name
    assert rows(engine, "select player_name from players order by player_id") == [
        ("Nick",),
        ("Plain Name",),
    ]


def test_unknown_league_has_a_clear_message(made_up_league):
    with pytest.raises(SystemExit) as stop:
        main(["load", "--league", "nope"])
    assert stop.value.code == "Unknown league 'nope'. Known in leagues.toml: made-up."


def test_load_adds_views_to_an_existing_database_and_refreshes_touches(engine, made_up_league):
    load.run("made-up", engine)
    with engine.begin() as conn:  # a database loaded before views.sql existed
        conn.execute(text("drop materialized view touches cascade"))
        conn.execute(text("drop view v_time_to_shot, v_metres, v_actions"))
        conn.execute(text("drop function ball_x"))
    load.run("made-up", engine)
    assert rows(engine, "select count(*) from touches") == [(2,)]  # not the failed reception
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into events (match_id, idx, period, ts, possession, possession_team_id, "
                "type, team_id, x) values (1, 4, 2, 5, 1, 1, 'Pass', 1, 50)"
            )
        )
    load.run("made-up", engine)
    assert rows(engine, "select count(*) from touches") == [(3,)]
    assert rows(engine, "select count(*) from v_metres") == [(0,)]


# ---- views.sql: one made-up match per case, team 1 attacks, team 2 is the opponent ----

VIEWS_SCHEMA = "test_views"


def ev(
    ts,
    kind,
    player,
    x,
    end_x=None,
    *,
    team=1,
    has_ball=1,
    poss=1,
    outcome=None,
    period=1,
    xg=None,
    shot_type=None,
):
    return {
        "ts": ts, "type": kind, "player_id": player, "x": x, "end_x": end_x, "team_id": team,
        "possession_team_id": has_ball, "possession": poss, "outcome": outcome, "period": period,
        "xg": xg, "shot_type": shot_type,
    }  # fmt: skip


def receipt(ts, player, x, **extra):
    return ev(ts, "Ball Receipt*", player, x, **extra)


def carry(ts, player, x, end_x, **extra):
    return ev(ts, "Carry", player, x, end_x, **extra)


def pas(ts, player, x, end_x, **extra):
    return ev(ts, "Pass", player, x, end_x, **extra)


def shot(ts, player, x, xg, shot_type="Open Play", **extra):
    return ev(ts, "Shot", player, x, 105, xg=xg, shot_type=shot_type, outcome="Saved", **extra)


def opponent(ts, kind="Interception", x=60, poss=2):
    return ev(ts, kind, 99, x, team=2, has_ball=2, poss=poss)


def pass_then_team_mate(release):
    """Player 1 passes 30 -> 40 after `release` s; player 2 then carries 40 -> 80 in 10 s."""
    arrival = release + 1
    return [
        receipt(0, 1, 30),
        pas(release, 1, 30, 40),
        receipt(arrival, 2, 40),
        carry(arrival, 2, 40, 80),
        pas(arrival + 10, 2, 80, 85),
    ]


def one_pass(start=30, end=50):
    return [receipt(0, 1, start), pas(2, 1, start, end), receipt(3, 2, end)]


CASES = {
    "forward": one_pass(),
    "backward": one_pass(50, 35),
    "square": one_pass(40, 40),
    "carry_pass": [receipt(0, 1, 30), carry(0, 1, 30, 36), pas(2, 1, 36, 50), receipt(3, 2, 50)],
    "failed_pass": [receipt(0, 1, 30), pas(2, 1, 30, 50, outcome="Incomplete"), opponent(3)],
    "carry_failed_pass": [
        receipt(0, 1, 30),
        carry(0, 1, 30, 36),
        pas(2, 1, 36, 50, outcome="Incomplete"),
        opponent(3),
    ],
    "carry_dispossessed": [
        receipt(0, 1, 30),
        carry(0, 1, 30, 36),
        ev(2, "Dispossessed", 1, 36),
        opponent(3, "Ball Recovery"),
    ],
    "team_mate_loses": [
        receipt(0, 1, 30),
        pas(1, 1, 30, 40),
        receipt(2, 2, 40),
        carry(2, 2, 40, 45),
        ev(8, "Miscontrol", 2, 45),
        opponent(9, "Ball Recovery"),
    ],
    "team_mate_carries": [
        receipt(0, 1, 30),
        pas(2, 1, 30, 50),
        receipt(3, 2, 50),
        carry(3, 2, 50, 65),
        pas(8, 2, 65, 65),
    ],
    "three_passes": [
        receipt(0, 1, 30),
        pas(1, 1, 30, 40),
        receipt(2, 2, 40),
        pas(4, 2, 40, 55),
        receipt(5, 3, 55),
        pas(7, 3, 55, 70),
        receipt(9, 4, 70),
    ],
    "quick": pass_then_team_mate(1),
    "slow": pass_then_team_mate(10),
    "mid_carry": [
        receipt(0, 1, 30),
        pas(4, 1, 30, 40),
        receipt(5, 2, 40),
        carry(5, 2, 40, 80),
        pas(25, 2, 80, 80),
    ],
    "late_arrival": [receipt(0, 1, 30), pas(14, 1, 30, 60), receipt(16, 2, 60)],
    "opponent_takes": [
        receipt(0, 1, 30),
        pas(1, 1, 30, 40),
        receipt(2, 2, 40),
        carry(2, 2, 40, 45),
        pas(6, 2, 45, 60, outcome="Incomplete"),
        opponent(8),
        ev(12, "Ball Recovery", 3, 70, poss=3),
        pas(13, 3, 70, 90, poss=3),
    ],
    "free_kick": [
        receipt(0, 1, 30),
        pas(1, 1, 30, 40),
        receipt(2, 2, 40),
        carry(2, 2, 40, 45),
        ev(4, "Foul Won", 2, 45),
        pas(10, 3, 45, 65, poss=2),
        receipt(11, 4, 65, poss=2),
    ],
    "failed_reception": [receipt(0, 1, 30, outcome="Incomplete")],
    "half_end": [receipt(2700, 1, 30), pas(1, 2, 60, 70, period=2)],
    "shots": one_pass() + [shot(14, 2, 90, 0.1), shot(16, 2, 90, 0.2), shot(31, 2, 90, 0.4)],
    "shot_after_turnover": one_pass()
    + [opponent(5), ev(7, "Ball Recovery", 2, 80, poss=3), shot(9, 2, 90, 0.3, poss=3)],
    "shot_after_corner": one_pass()
    + [pas(8, 3, 105, 95, poss=2), receipt(9, 2, 95, poss=2), shot(10, 2, 95, 0.3, poss=2)],
    "penalty": one_pass() + [shot(10, 2, 94, 0.76, "Penalty", poss=2)],
    "late_loss": one_pass() + [opponent(20)],
    "shot_at_40": one_pass() + [shot(40, 2, 90, 0.1)],
    "shot_after_stoppage": one_pass() + [shot(40, 2, 90, 0.1, poss=2)],
    "shot_after_lost_ball": one_pass() + [opponent(5), shot(40, 2, 90, 0.1, poss=3)],
}
MATCH = {name: number for number, name in enumerate(CASES, start=1)}


@pytest.fixture(scope="module")
def views():
    admin = load.connect(wait=5)
    with admin.begin() as conn:
        conn.execute(text(f"drop schema if exists {VIEWS_SCHEMA} cascade"))
        conn.execute(text(f"create schema {VIEWS_SCHEMA}"))
    engine = load.connect(connect_args={"options": f"-csearch_path={VIEWS_SCHEMA}"})
    load.create_tables(engine)
    events = [
        {**event, "match_id": MATCH[name], "idx": idx}
        for name, case in CASES.items()
        for idx, event in enumerate(case, start=1)
    ]
    columns = list(events[0])
    with engine.begin() as conn:
        conn.execute(
            text("insert into matches values (:m, 1, 'made-up')"),
            [{"m": m} for m in MATCH.values()],
        )
        conn.execute(
            text(
                f"insert into events ({', '.join(columns)}) "
                f"values ({', '.join(':' + c for c in columns)})"
            ),
            events,
        )
    load.create_views(engine)
    yield engine
    engine.dispose()
    with admin.begin() as conn:
        conn.execute(text(f"drop schema {VIEWS_SCHEMA} cascade"))
    admin.dispose()


def first(engine, case, view="v_metres"):
    """The row of player 1's reception, the first event of the case."""
    query = text(f"select * from {view} where match_id = :m and idx = 1")
    with engine.connect() as conn:
        return conn.execute(query, {"m": MATCH[case]}).mappings().one()


def metres(engine, case):
    row = first(engine, case)
    return tuple(row[c] for c in ("pass_m", "carry_m", "indirect_15", "total_15", "lost"))


@pytest.mark.parametrize(
    "case, expected",  # pass, carry, indirect, total, lost
    [
        ("forward", (20, 0, 0, 20, False)),
        ("backward", (-15, 0, 0, -15, False)),
        ("square", (0, 0, 0, 0, False)),
        ("carry_pass", (14, 6, 0, 20, False)),
        ("failed_pass", (0, 0, 0, 0, True)),
        ("carry_failed_pass", (0, 6, 0, 6, True)),
        ("carry_dispossessed", (0, 6, 0, 6, True)),
        ("team_mate_loses", (10, 0, 5, 15, False)),
        ("team_mate_carries", (20, 0, 15, 35, False)),
        ("three_passes", (10, 0, 30, 40, False)),
        ("quick", (10, 0, 40, 50, False)),
        ("slow", (10, 0, 16, 26, False)),  # 4 of the 10 s carry fit in
        ("mid_carry", (10, 0, 20, 30, False)),  # half of the 20 s carry
        ("late_arrival", (30, 0, 0, 15, False)),  # half way through the pass at 15 s
        ("opponent_takes", (10, 0, 5, 15, False)),
        ("free_kick", (10, 0, 25, 35, False)),
    ],
)
def test_metres(views, case, expected):
    assert metres(views, case) == pytest.approx(expected)


def test_direct_metres_and_release_time(views):
    row = first(views, "carry_pass")
    assert (row["direct_m"], row["release_time"]) == (20, 2)
    assert row["attempted_pass"] and row["completed_pass"]
    failed = first(views, "failed_pass")
    assert failed["attempted_pass"] and not failed["completed_pass"]


@pytest.mark.parametrize(
    "case, direct, sent",
    [
        ("forward", 20, 20),
        ("backward", -15, -15),
        ("failed_pass", 0, 20),  # where the pass ended
        ("carry_failed_pass", 6, 20),  # carry 30 -> 36, then the failed pass to 50
        ("carry_dispossessed", 6, 6),  # no pass: the carry only
    ],
)
def test_a_failed_pass_is_sent_as_far_as_it_ended(views, case, direct, sent):
    row = first(views, case)
    assert (row["direct_m"], row["sent_m"]) == pytest.approx((direct, sent))


def test_total_is_direct_plus_indirect_when_own_action_ends_in_time(views):
    found = rows(
        views,
        "select total_15, direct_m + indirect_15 from v_metres where own_end_ts <= ts + 15",
    )
    assert len(found) > 20
    for total, parts in found:
        assert total == pytest.approx(parts)


def test_failed_reception_is_not_an_action(views):
    query = f"select count(*) from v_actions where match_id = {MATCH['failed_reception']}"
    assert rows(views, query) == [(0,)]


def test_last_reception_of_a_half(views):
    row = first(views, "half_end")
    assert not row["attempted_pass"] and not row["lost"]
    assert row["release_time"] is None
    assert (row["direct_m"], row["total_15"], row["quarter"]) == (0, 0, 2)
    assert row["own_end_ts"] == row["ts"]


@pytest.mark.parametrize(
    "case, xg_15, xg_30, kept_15, kept_30",
    [
        ("shots", 0.1, 0.3, True, True),  # shots at 14, 16 and 31 s
        ("shot_after_turnover", 0, 0, False, False),
        ("shot_after_corner", 0.3, 0.3, True, True),
        ("penalty", 0, 0, True, True),
        ("late_loss", 0, 0, True, False),
    ],
)
def test_xg_and_kept(views, case, xg_15, xg_30, kept_15, kept_30):
    row = first(views, case)
    assert (row["xg_15"], row["xg_30"]) == pytest.approx((xg_15, xg_30))
    assert (row["kept_15"], row["kept_30"]) == (kept_15, kept_30)


@pytest.mark.parametrize(
    "case, shot_after",
    [("shot_at_40", 40), ("shot_after_stoppage", None), ("shot_after_lost_ball", None)],
)
def test_time_to_shot(views, case, shot_after):
    assert first(views, case, "v_time_to_shot")["shot_after"] == shot_after
