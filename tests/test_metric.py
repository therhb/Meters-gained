"""metric.py on synthetic data: no database, no download."""

import numpy as np
import pandas as pd
import pytest

from metres import load, metric


def rows(n, **columns):
    """Rows as metric.ROWS_SQL returns them; every column can be given."""
    base = {
        "match_id": 1, "idx": np.arange(n), "match_week": 1, "player_id": 1, "team_id": 1,
        "possession_team_id": 1, "position": "Center Midfield", "x": 30.0, "y": 34.0,
        "pressed": False, "attempted_pass": True, "completed_pass": True, "lost": False,
        "release_time": 1.0, "pass_m": 0.0, "carry_m": 0.0, "direct_m": 0.0, "sent_m": 0.0,
        "indirect_15": 0.0,
        "total_15": 0.0, "xg_15": 0.0, "xg_30": 0.0, "kept_15": True, "kept_30": True,
        "quarter": 0,
    }  # fmt: skip
    return pd.DataFrame({**base, **columns}, index=range(n))


def league(seed=1, matches=200, per_match=600):
    """Pure noise: no player, release time or distance has any effect on anything."""
    rng = np.random.default_rng(seed)
    n = matches * per_match
    match = np.repeat(np.arange(matches), per_match)
    team = rng.integers(0, 20, n)
    # five players per team: two central midfielders and three others
    squad = rng.integers(0, 5, n)
    positions = np.array(
        ["Center Midfield", "Left Defensive Midfield", "Left Center Back", "Right Back",
         "Center Forward"]
    )  # fmt: skip
    direct = rng.normal(5, 10, n)
    kept = rng.random(n) > 0.1
    xg = np.where(kept, rng.random(n) * 0.02, 0)
    return rows(
        n,
        match_id=match,
        match_week=match * 38 // matches + 1,
        team_id=team,
        possession_team_id=team,
        player_id=team * 10 + squad,
        position=positions[squad],
        x=rng.random(n) * 80,
        y=rng.random(n) * 68,
        pressed=rng.random(n) < 0.3,
        release_time=rng.exponential(2, n),
        pass_m=direct,
        direct_m=direct,
        sent_m=direct,
        indirect_15=rng.normal(5, 10, n),
        total_15=rng.normal(10, 12, n),
        lost=rng.random(n) < 0.1,
        xg_15=xg,
        xg_30=xg,
        kept_15=kept,
        kept_30=kept,
        quarter=rng.integers(0, 6, n),
    )


def names(df):
    pairs = df[["player_id", "team_id"]].drop_duplicates()
    return pairs.assign(player=pairs["player_id"].astype(str), team=pairs["team_id"].astype(str))


@pytest.fixture(scope="module")
def noise():
    return metric.prepare(league())


def test_zone_and_spot_edges():
    x = [0, 6.99, 7, 17.49, 17.5, 52.5, 69.9, 34, 34, 34, 34, 34]
    y = [0, 0, 0, 0, 0, 0, 0, 14.99, 15, 53, 53.01, 40.8]
    df = metric.prepare(rows(len(x), x=x, y=y))
    zone_x, lane = df["zone"] // 2 // 3, df["zone"] // 2 % 3
    assert zone_x.tolist()[:7] == [0, 0, 0, 0, 1, 3, 3]
    assert lane.tolist()[7:11] == [0, 1, 1, 2]
    spot_x, spot_y = df["spot"] // 2 // 5, df["spot"] // 2 % 5
    assert spot_x.tolist()[:7] == [0, 0, 1, 2, 2, 7, 9]
    assert spot_y.tolist()[11] == 3
    pressed = metric.prepare(rows(1, pressed=True))
    assert pressed["zone"][0] % 2 == 1 and pressed["spot"][0] % 2 == 1


def test_input_rows():
    df = metric.prepare(
        rows(
            4,
            x=[69.9, 70, 30, 30],
            position=["Center Midfield", "Center Midfield", "Goalkeeper", "Center Midfield"],
            possession_team_id=[1, 1, 1, 2],
            release_time=25.0,
        )
    )
    assert df["x"].tolist() == [69.9]
    assert df["release_time"].tolist() == [10]


def test_position_groups():
    positions = {
        "Right Center Midfield": "CM",
        "Center Defensive Midfield": "CM",
        "Center Attacking Midfield": "AMW",
        "Left Midfield": "AMW",
        "Right Wing": "AMW",
        "Right Center Back": "CB",
        "Left Wing Back": "FB",
        "Left Center Forward": "CF",
        "Striker": "CF",
    }
    df = metric.prepare(rows(len(positions), position=list(positions)))
    assert df["group"].tolist() == list(positions.values())


def test_residuals_average_zero_in_every_cell(noise):
    residual = metric.residuals(noise, "direct_m")
    means = residual.groupby([noise["group"], noise["zone"]]).mean()
    assert len(means) == 4 * 24  # no attacking midfielder in this league
    assert means.abs().max() == pytest.approx(0, abs=1e-9)


def test_planted_player_ranks_first():
    raw = league(seed=2)
    raw.loc[raw["player_id"] == 71, ["direct_m", "pass_m"]] += 4
    df = metric.prepare(raw)
    players, summary = metric.question_1(df, names(df))
    assert players.iloc[0]["player_id"] == 71
    assert players.iloc[0]["direct_m_percentile"] == pytest.approx(
        100 * (len(players) - 1) / len(players)
    )
    assert players.iloc[0]["direct_m_lo"] < players.iloc[0]["direct_m"]
    assert players.iloc[0]["direct_m"] < players.iloc[0]["direct_m_hi"]
    assert summary["players"] == len(players) == 40


def test_random_data_does_not_repeat():
    """Averaged over seeds: one league of 40 midfielders is too few for one correlation."""
    found = []
    for seed in range(8):
        halves = metric.half_values(metric.prepare(league(seed=seed)), "direct_m")
        found.append(metric.correlation(halves["first"], halves["second"]))
    assert np.mean(found) == pytest.approx(0, abs=0.15)


def test_random_data_gives_no_q2_difference(noise):
    q2 = metric.question_2(noise)
    difference = q2["quick_minus_slow"]
    assert difference["total_15"]["value"] == pytest.approx(0, abs=5)  # per 10, sd 120
    assert difference["lost"]["value"] == pytest.approx(0, abs=1)  # per 100
    assert difference["xg_15"]["value"] == pytest.approx(0, abs=0.05)
    assert q2["check_same_pass_end_indirect_15"]["value"] == pytest.approx(0, abs=5)
    assert sum(b["n"] for b in q2["bins"]) == q2["actions"]


def test_random_data_gives_no_q3_difference(noise):
    q3 = metric.question_3(noise)
    for secs in ("xg_15", "xg_30"):
        for side in ("forward", "over_20"):
            assert q3["verdicts"][secs][side]["value"] == pytest.approx(0, abs=0.05)
    assert sum(b["n"] for b in q3["table"]) == q3["actions"]


def test_q3_groups_a_failed_forward_pass_by_where_it_ended():
    # he did not move the ball himself; the failed pass ended 25 m further forward
    df = metric.prepare(rows(3, completed_pass=False, lost=True, direct_m=0.0, sent_m=25.0))
    found = {row["bin"]: row["n"] for row in metric.question_3(df)["table"]}
    assert found == dict.fromkeys(metric.METRE_BINS, 0) | {"over 20 m": 3}


def test_q3_finds_a_planted_effect():
    raw = league(seed=3)
    far = raw["sent_m"] > 20
    raw.loc[far & raw["kept_15"], ["xg_15", "xg_30"]] += 0.01  # 1 xG per 100 actions
    # half of the long balls failed: own metres 0, but they still count as sent far
    failed = far & (np.arange(len(raw)) % 2 == 0)
    raw.loc[failed, ["direct_m", "pass_m"]] = 0.0
    raw.loc[far, "kept_30"] &= np.arange(far.sum()) % 3 > 0  # and are lost more often
    q3 = metric.question_3(metric.prepare(raw))
    for secs in ("xg_15", "xg_30"):
        found = q3["verdicts"][secs]["over_20"]
        assert found["verdict"] == "higher"
        assert found["value"] == pytest.approx(1, abs=0.1)
    assert q3["loss_30_over_20_minus_not_forward"]["verdict"] == "higher"


def test_within_cell_difference_ignores_where_the_arms_are():
    # cell 0 is all high values and mostly quick; inside each cell quick is 1 higher
    cell = np.array([0, 0, 0, 1, 1, 1])
    arm = np.array([0, 0, 1, 0, 1, 1])
    value = np.array([11.0, 11, 10, 2, 1, 1])
    W = np.ones((1, 1))
    found = metric.within_cell_difference(W, np.zeros(6, int), cell, 2, arm, value)
    assert found[0] == pytest.approx(1)


def test_rules_fixed_in_advance():
    assert [metric.repeatability(r) for r in (0.5, 0.3, 0.29)] == [
        "repeatable",
        "weak signal",
        "not repeatable",
    ]
    assert metric.comparison(np.array([1.0, 0.5, 2]))["verdict"] == "higher"
    assert metric.comparison(np.array([-1.0, -2, -0.5]))["verdict"] == "lower"
    assert metric.comparison(np.array([1.0, -1, 2]))["verdict"] == "no detectable difference"


def test_holdout_waits_for_the_tag(monkeypatch, tmp_path):
    monkeypatch.setattr(metric, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(metric, "method_tagged", lambda: False)
    with pytest.raises(load.LoadError, match="method-v2"):
        metric.run("la-liga")


def test_display_numbers_are_plain_league_averages(noise):
    players, _ = metric.question_1(noise, names(noise))
    shown = metric.display(noise, players)
    cm = noise[noise["group"] == "CM"]
    assert shown["league_average"]["direct_m"] == pytest.approx(cm["direct_m"].mean())
    assert shown["league_average"]["xg_30"] == pytest.approx(100 * cm["xg_30_kept"].mean())
    assert len(shown["players"]) == len(players)


def test_holdout_run_writes_every_file(monkeypatch, tmp_path):
    raw = league()
    shots = pd.DataFrame({"match_id": raw["match_id"], "idx": raw["idx"], "shot_after": np.nan})
    shots.loc[::9, "shot_after"] = 12.0
    monkeypatch.setattr(metric, "read_league", lambda *_: (raw, shots, names(raw)))
    monkeypatch.setattr(metric, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(metric, "method_tagged", lambda: True)
    metric.run("la-liga", engine=object())
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "la-liga_display.json",
        "la-liga_players.csv",
        "la-liga_summary.json",
        "players.png",
        "quarters.png",
        "time_and_metres.png",
    ]
