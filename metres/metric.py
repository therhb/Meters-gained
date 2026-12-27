"""Q1 to Q4, time to shot, extra checks and the hypothesis test, all in pandas and numpy.

Every bootstrap works on per-match sums: a matrix of match weights `W` (the first row counts each
match once and gives the estimate, the other rows are resamples of whole matches) times a table
of sums per match.
"""

import json
import subprocess

import numpy as np
import pandas as pd
from scipy import stats
from sqlalchemy import Engine, text

from metres import charts, load

RESULTS_DIR = load.ROOT / "results"
HYPOTHESES_FILE = load.ROOT / "examples" / "hypotheses.json"
METHOD_TAG = "method-v1"

RESAMPLES = 300
SEED = 2015
MAX_X = 70
MAX_RELEASE = 10

CM_POSITIONS = [
    "Left Defensive Midfield",
    "Center Defensive Midfield",
    "Right Defensive Midfield",
    "Left Center Midfield",
    "Center Midfield",
    "Right Center Midfield",
]
GROUPS = ["CM", "CB", "FB", "CF", "AMW"]
ZONES = 4 * 3 * 2  # x // 17.5, three lanes, pressed
SPOTS = 10 * 5 * 2  # x // 7, min(y // 13.6, 4), pressed

SCALE = {  # metres per 10 receptions, losses and xG per 100, release time in seconds
    "direct_m": 10,
    "pass_m": 10,
    "carry_m": 10,
    "indirect_15": 10,
    "total_15": 10,
    "lost": 100,
    "loss_15": 100,
    "loss_30": 100,
    "xg_15": 100,
    "xg_30": 100,
    "release_time": 1,
}
TRAITS = ["direct_m", "pass_m", "carry_m", "lost", "release_time"]
SHOWN = ["indirect_15", "total_15"]  # depend on teammates: shown, never ranked
MIN_N = 500
MIN_PASSES = 400
MIN_HALF = 200

RELEASE_EDGES = [0.5, 1, 2, 3, 5]
RELEASE_BINS = ["up to 0.5 s", "0.5-1 s", "1-2 s", "2-3 s", "3-5 s", "over 5 s"]
METRE_EDGES = [0, 5, 10, 20]
METRE_BINS = ["0 or backwards", "0-5 m", "5-10 m", "10-20 m", "over 20 m"]
SHOT_LIMITS = [5, 10, 15, 20, 30, 45, 60]

ROWS_SQL = """
select v.match_id, v.idx, m.match_week, v.player_id, v.team_id, v.possession_team_id, v.position,
       v.x, v.y, v.pressed, v.attempted_pass, v.completed_pass, v.lost,
       v.release_time::float as release_time, v.pass_m, v.carry_m, v.direct_m, v.indirect_15,
       v.total_15, v.xg_15, v.xg_30, v.kept_15, v.kept_30, v.quarter::int as quarter
from v_metres v join matches m using (match_id)
where m.league = :league
order by v.match_id, v.idx
"""

SHOTS_SQL = """
select t.match_id, t.idx, t.shot_after::float as shot_after
from v_time_to_shot t join matches m using (match_id)
where m.league = :league
"""


def prepare(rows: pd.DataFrame) -> pd.DataFrame:
    """The shared input of every question: own possession, x < 70, no goalkeepers."""
    keep = (
        (rows["x"] < MAX_X)
        & (rows["possession_team_id"] == rows["team_id"])
        & (rows["position"] != "Goalkeeper")
    )
    df = rows[keep].reset_index(drop=True)

    position = df["position"].fillna("").astype(str)
    df["group"] = np.select(
        [
            position.isin(CM_POSITIONS),
            position.str.contains("Center Back"),
            position.str.contains("Back"),
            position.str.contains("Forward|Striker"),
        ],
        GROUPS[:4],
        default="AMW",
    )
    # 1e-6: y = 40.8 must fall in the fourth strip despite 40.8 / 13.6 < 3 in floats
    lane = np.select([df["y"] < 15, df["y"] <= 53], [0, 1], default=2)
    zone_x = np.minimum(df["x"] // 17.5, 3).astype(int)
    spot_x = np.minimum(df["x"] // 7, 9).astype(int)
    spot_y = np.minimum(np.floor(df["y"] / 13.6 + 1e-6), 4).astype(int)
    pressed = df["pressed"].astype(int)
    df["zone"] = (zone_x * 3 + lane) * 2 + pressed
    df["spot"] = (spot_x * 5 + spot_y) * 2 + pressed

    for column in ["pass_m", "carry_m", "direct_m", "indirect_15", "total_15"]:
        df[column] = df[column].astype(float).round(3)  # remove single precision noise
    df["release_time"] = df["release_time"].astype(float).clip(upper=MAX_RELEASE)
    df["lost"] = df["lost"].astype(float)
    for secs in (15, 30):
        kept = df[f"kept_{secs}"].astype(bool)
        df[f"loss_{secs}"] = (~kept).astype(float)
        df[f"xg_{secs}"] = df[f"xg_{secs}"].astype(float)
        df[f"xg_{secs}_kept"] = df[f"xg_{secs}"].where(kept)
    return df


# ---- bootstrap helpers ----


def match_weights(n_matches: int, resamples: int = RESAMPLES) -> np.ndarray:
    """Row 0 is the data itself; every other row resamples whole matches with replacement."""
    rng = np.random.default_rng(SEED)
    drawn = rng.multinomial(n_matches, np.full(n_matches, 1 / n_matches), size=resamples)
    return np.vstack([np.ones(n_matches), drawn])


def match_codes(df: pd.DataFrame) -> tuple[np.ndarray, int]:
    codes, uniques = pd.factorize(df["match_id"], sort=True)
    return codes, len(uniques)


def sums(W, match, cell, n_cells, value=None) -> np.ndarray:
    """Weighted sum (or count, without `value`) per draw and cell."""
    key = np.asarray(match, np.int64) * n_cells + cell
    flat = np.bincount(key, weights=value, minlength=W.shape[1] * n_cells)
    return W @ flat.reshape(W.shape[1], n_cells)


def divide(a, b) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)


def adjusted_means(W, match, cell, n_cells, group, n_groups, value):
    """Mean per group of `value - cell mean + overall mean`. Returns (means, counts) per draw.

    Rows without a value are left out of the cell means too.
    """
    ok = ~np.isnan(value)
    match, cell, group, value = match[ok], cell[ok], group[ok], value[ok]
    key = cell * n_groups + group
    shape = (len(W), n_cells, n_groups)
    n = sums(W, match, key, n_cells * n_groups).reshape(shape)
    s = sums(W, match, key, n_cells * n_groups, value).reshape(shape)
    cell_mean = np.nan_to_num(divide(s.sum(2), n.sum(2)))
    overall = divide(s.sum((1, 2)), n.sum((1, 2)))
    count = n.sum(1)
    residual = s.sum(1) - (n * cell_mean[:, :, None]).sum(1)
    return divide(residual, count) + overall[:, None], count


def merge_groups(means, counts, groups) -> np.ndarray:
    """Mean of several groups of adjusted_means taken together."""
    total = (np.nan_to_num(means[:, groups]) * counts[:, groups]).sum(1)
    return divide(total, counts[:, groups].sum(1))


def within_cell_difference(W, match, cell, n_cells, arm, value) -> np.ndarray:
    """Arm 0 minus arm 1 inside each cell, averaged by cell size.

    Arm 2 is neither side of the comparison; it only counts towards the size of the cell.
    """
    ok = ~np.isnan(value)
    match, cell, arm, value = match[ok], cell[ok], arm[ok], value[ok]
    key = cell * 3 + arm
    shape = (len(W), n_cells, 3)
    n = sums(W, match, key, n_cells * 3).reshape(shape)
    s = sums(W, match, key, n_cells * 3, value).reshape(shape)
    difference = divide(s[:, :, 0], n[:, :, 0]) - divide(s[:, :, 1], n[:, :, 1])
    size = np.where(np.isnan(difference), 0, n.sum(2))
    return divide((np.nan_to_num(difference) * size).sum(1), size.sum(1))


def estimate(draws: np.ndarray, scale: float = 1) -> dict:
    """Point value and 90% interval."""
    resampled = draws[1:][~np.isnan(draws[1:])]
    lo, hi = np.percentile(resampled, [5, 95]) if len(resampled) else (np.nan, np.nan)
    return {"value": draws[0] * scale, "lo": lo * scale, "hi": hi * scale}


def comparison(draws: np.ndarray, scale: float = 1) -> dict:
    """A difference with its verdict: the rule fixed in advance for Q2 and Q3."""
    result = estimate(draws, scale)
    if result["lo"] > 0:
        result["verdict"] = "higher"
    elif result["hi"] < 0:
        result["verdict"] = "lower"
    else:
        result["verdict"] = "no detectable difference"
    return result


# ---- Q1 ----


def cell_of(df: pd.DataFrame) -> np.ndarray:
    """(group, zone), the cell that Q1 residuals are measured against."""
    return df["group"].map(GROUPS.index).to_numpy() * ZONES + df["zone"].to_numpy()


def residuals(df: pd.DataFrame, trait: str) -> pd.Series:
    """Trait minus its mean in (group, zone); missing where the trait is."""
    return df[trait] - df.groupby(["group", "zone"])[trait].transform("mean")


def player_values(df: pd.DataFrame, trait: str, W: np.ndarray, min_n: int) -> pd.DataFrame:
    """Value (league mean + edge) of every CM with `min_n` actions, per draw.

    Returns one column per (player_id, team_id) and one row per draw.
    """
    data = df[df[trait].notna()]
    match = pd.Categorical(data["match_id"], categories=np.unique(df["match_id"])).codes
    cm = (data["group"] == "CM").to_numpy()
    pairs = pd.MultiIndex.from_frame(data[["player_id", "team_id"]])
    counts = pairs[cm].value_counts()
    players = counts[counts >= min_n].index.sort_values()
    teams = pd.Index(np.unique(df["team_id"]))

    n_players, n_teams = len(players), len(teams)
    n_units = n_players + n_teams + 1  # players, team styles, everyone else
    unit = np.full(len(data), n_units - 1)
    player = players.get_indexer(pairs)
    unit[cm & (player >= 0)] = player[cm & (player >= 0)]
    unit[~cm] = n_players + teams.get_indexer(data["team_id"])[~cm]

    n_cells = len(GROUPS) * ZONES
    key = unit * n_cells + cell_of(data)
    shape = (len(W), n_units, n_cells)
    value = data[trait].to_numpy(float)
    n = sums(W, match, key, n_units * n_cells).reshape(shape)
    s = sums(W, match, key, n_units * n_cells, value).reshape(shape)

    cell_mean = np.nan_to_num(divide(s.sum(1), n.sum(1)))
    residual = divide(s.sum(2) - (n * cell_mean[:, None, :]).sum(2), n.sum(2))
    own = residual[:, :n_players]
    team_of = n_players + teams.get_indexer(players.get_level_values("team_id"))
    style = np.nan_to_num(residual[:, team_of])

    # weighted regression of own on team style; edge is what is left over
    weight = np.where(np.isnan(own), 0, n.sum(2)[:, :n_players])
    y = np.nan_to_num(own)
    total = weight.sum(1, keepdims=True)
    x_mean = divide((weight * style).sum(1, keepdims=True), total)
    y_mean = divide((weight * y).sum(1, keepdims=True), total)
    spread = (weight * (style - x_mean) ** 2).sum(1, keepdims=True)
    slope = np.nan_to_num(
        divide((weight * (style - x_mean) * (y - y_mean)).sum(1, keepdims=True), spread)
    )
    edge = own - y_mean - slope * (style - x_mean)

    cm_cells = slice(GROUPS.index("CM") * ZONES, (GROUPS.index("CM") + 1) * ZONES)
    league_mean = divide(s[:, :, cm_cells].sum((1, 2)), n[:, :, cm_cells].sum((1, 2)))
    result = pd.DataFrame(league_mean[:, None] + edge, columns=players)
    result.attrs["league_mean"] = league_mean[0]
    return result


def season_halves(df: pd.DataFrame) -> list[pd.DataFrame]:
    first = df["match_week"] <= df["match_week"].max() / 2
    return [df[first], df[~first]]


def half_values(df: pd.DataFrame, trait: str) -> pd.DataFrame:
    """Value in each half of the season, for players with 200 actions in both."""
    columns = []
    for half in season_halves(df):
        W = np.ones((1, half["match_id"].nunique()))
        columns.append(player_values(half, trait, W, MIN_HALF).iloc[0])
    return pd.concat(columns, axis=1, keys=["first", "second"], join="inner").dropna()


def correlation(a: pd.Series, b: pd.Series) -> float:
    pair = pd.concat([a, b], axis=1).dropna()
    if len(pair) < 3:
        return np.nan
    return float(np.corrcoef(pair.iloc[:, 0], pair.iloc[:, 1])[0, 1])


def repeatability(r: float) -> str:
    """The Q1 rule fixed in advance."""
    if r >= 0.5:
        return "repeatable"
    if r >= 0.3:
        return "weak signal"
    return "not repeatable"


def question_1(df: pd.DataFrame, names: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Profiles of the players (one row per player and team) and the league level results."""
    W = match_weights(df["match_id"].nunique())
    cm = df[df["group"] == "CM"]
    counts = cm.groupby(["player_id", "team_id"]).agg(
        n=("match_id", "size"), passes=("release_time", "count")
    )
    table = counts[counts["n"] >= MIN_N].copy()
    edges, stability, halves = {}, {}, {}
    for trait in TRAITS + SHOWN:
        min_n = MIN_PASSES if trait == "release_time" else MIN_N
        values = player_values(df, trait, W, min_n)
        scale = SCALE[trait]
        with np.errstate(invalid="ignore"):
            lo, hi = np.nanpercentile(values.to_numpy()[1:], [5, 95], axis=0)
        point = values.iloc[0] * scale
        columns = pd.DataFrame(
            {trait: point, f"{trait}_lo": lo * scale, f"{trait}_hi": hi * scale},
            index=values.columns,
        )
        compared = point[point.index.isin(table.index)].dropna()
        columns[f"{trait}_percentile"] = pd.Series(
            100 * (compared.rank(method="min") - 1) / len(compared), index=compared.index
        )
        table = table.join(columns)
        edges[trait] = point - values.attrs["league_mean"] * scale

        halves[trait] = half_values(df, trait) * scale
        r = correlation(halves[trait]["first"], halves[trait]["second"])
        stability[trait] = {"correlation": r, "players": len(halves[trait])}
        if trait in TRAITS:
            stability[trait]["verdict"] = repeatability(r)

    listed = pd.DataFrame({t: edges[t] for t in TRAITS}).reindex(table.index)
    clipped = df.assign(direct_m=df["direct_m"].clip(lower=0))
    no_backwards = player_values(clipped, "direct_m", W[:1], MIN_N).iloc[0]

    def top_10(values):
        return set(values.reindex(table.index).nlargest(10).index)

    named = table.reset_index().merge(names, on=["player_id", "team_id"], how="left")
    half_table = halves["direct_m"].reset_index().merge(names, on=["player_id", "team_id"])
    summary = {
        "players": len(table),
        "stability": stability,
        "trait_correlations": {
            f"{a} / {b}": correlation(listed[a], listed[b])
            for i, a in enumerate(TRAITS)
            for b in TRAITS[i + 1 :]
        },
        "top_10_overlap_without_backward_metres": len(
            top_10(table["direct_m"]) & top_10(no_backwards)
        ),
        "halves_direct_m": half_table[["player", "team", "first", "second"]].to_dict("records"),
    }
    first_columns = ["player_id", "player", "team_id", "team"]
    named = named[first_columns + [c for c in named.columns if c not in first_columns]]
    return named.sort_values("direct_m", ascending=False), summary


# ---- Q2, Q3, Q4 ----

Q2_OUTCOMES = {  # name in the results: column; xG only over kept actions
    "total_15": "total_15",
    "direct_m": "direct_m",
    "indirect_15": "indirect_15",
    "lost": "lost",
    "xg_15": "xg_15_kept",
    "xg_30": "xg_30_kept",
    "loss_15": "loss_15",
    "loss_30": "loss_30",
}


def question_2(df: pd.DataFrame) -> dict:
    passes = df[(df["group"] == "CM") & df["attempted_pass"] & df["release_time"].notna()]
    match, n_matches = match_codes(passes)
    W = match_weights(n_matches)
    spot = passes["spot"].to_numpy()
    release = passes["release_time"].to_numpy()
    bins = np.searchsorted(RELEASE_EDGES, release, side="left")
    arm = np.select([release <= 1, release > 2], [0, 1], default=2)

    by_bin = [{"bin": label} for label in RELEASE_BINS]
    verdict = {}
    for name, column in Q2_OUTCOMES.items():
        value = passes[column].to_numpy(float)
        means, counts = adjusted_means(W, match, spot, SPOTS, bins, len(RELEASE_BINS), value)
        for i, row in enumerate(by_bin):
            row[name] = estimate(means[:, i], SCALE[name])
            if name == "total_15":
                row["n"] = int(counts[0, i])
        difference = within_cell_difference(W, match, spot, SPOTS, arm, value)
        verdict[name] = comparison(difference, SCALE[name])

    # check: completed passes of 5 m or more, compared by where the pass ended
    long = (passes["completed_pass"] & (passes["direct_m"] >= 5)).to_numpy()
    end = passes["x"].to_numpy(float) + passes["direct_m"].to_numpy()
    band = np.clip(np.floor(end / 10.5 + 1e-6), 0, 9).astype(int)
    cell = band * 2 + passes["pressed"].to_numpy(int)
    check = within_cell_difference(
        W,
        match[long],
        cell[long],
        20,
        arm[long],
        passes["indirect_15"].to_numpy()[long],
    )
    return {
        "actions": len(passes),
        "bins": by_bin,
        "quick_minus_slow": verdict,
        "check_same_pass_end_indirect_15": comparison(check, SCALE["indirect_15"]),
    }


def question_3(df: pd.DataFrame) -> dict:
    cm = df[df["group"] == "CM"]
    match, n_matches = match_codes(cm)
    W = match_weights(n_matches)
    zone = cm["zone"].to_numpy()
    bins = np.searchsorted(METRE_EDGES, cm["direct_m"].to_numpy(), side="left")

    def by_metres(column):
        value = cm[column].to_numpy(float)
        return adjusted_means(W, match, zone, ZONES, bins, len(METRE_BINS), value)

    def verdicts(means, counts, scale):
        forward = merge_groups(means, counts, [1, 2, 3, 4])
        short = merge_groups(means, counts, [1, 2, 3])
        return {
            "forward": comparison(forward - means[:, 0], scale),
            "over_20": comparison(means[:, 4] - short, scale),
        }

    table = [{"bin": label, "n": int((bins == i).sum())} for i, label in enumerate(METRE_BINS)]
    main, check = {}, {}
    for name in ["xg_15", "loss_15", "xg_30", "loss_30", "lost"]:
        means, counts = by_metres(f"{name}_kept" if name.startswith("xg") else name)
        for i, row in enumerate(table):
            row[name] = estimate(means[:, i], SCALE[name])
        if name.startswith("xg"):
            main[name] = verdicts(means, counts, SCALE[name])
            # actions with a loss already have xG 0, so the check just keeps them in
            check[name] = verdicts(*by_metres(name), SCALE[name])
    disagreements = [
        f"{name} {side}"
        for name in main
        for side in main[name]
        if main[name][side]["verdict"] != check[name][side]["verdict"]
    ]
    return {
        "actions": len(cm),
        "table": table,
        "verdicts": main,
        "check_losses_as_zero": check,
        "disagreements": disagreements,
    }


def question_4(df: pd.DataFrame) -> list[dict]:
    cm = df[df["group"] == "CM"]
    match, n_matches = match_codes(cm)
    W = match_weights(n_matches)
    zone = cm["zone"].to_numpy()
    quarter = cm["quarter"].to_numpy(int)
    rows = [{"quarter": q + 1} for q in range(6)]
    for name in ["direct_m", "lost", "release_time", "xg_15", "xg_30"]:
        column = f"{name}_kept" if name.startswith("xg") else name
        means, _ = adjusted_means(W, match, zone, ZONES, quarter, 6, cm[column].to_numpy(float))
        for i, row in enumerate(rows):
            row[name] = estimate(means[:, i], SCALE[name])
    return rows


def time_to_shot(df: pd.DataFrame, shots: pd.DataFrame) -> dict:
    cm = df[df["group"] == "CM"].merge(shots, on=["match_id", "idx"], how="left")
    after = cm["shot_after"].dropna()
    return {
        "share_of_receptions": 100 * len(after) / len(cm),
        "median_seconds": after.median(),
        "share_within": {str(s): 100 * (after <= s).mean() for s in SHOT_LIMITS},
    }


# ---- extra checks and the hypothesis test ----


def extra_checks(df: pd.DataFrame) -> dict:
    """Do xG and the change from the first to the second half of a match repeat per player?"""
    result = {}
    for secs in (15, 30):
        halves = half_values(df, f"xg_{secs}_kept")
        result[f"xg_{secs}"] = {
            "correlation": correlation(halves["first"], halves["second"]),
            "players": len(halves),
        }
    changes = []
    for half in season_halves(df):
        residual = residuals(half, "direct_m")
        cm = half.assign(residual=residual, late=half["quarter"] >= 3)[half["group"] == "CM"]
        keys = ["player_id", "team_id"]
        enough = cm.groupby(keys).size() >= MIN_HALF
        means = cm.groupby(keys + ["late"])["residual"].mean().unstack()
        changes.append((means[True] - means[False])[enough].dropna())
    both = pd.concat(changes, axis=1, join="inner")
    result["direct_m_change_within_match"] = {
        "correlation": correlation(both.iloc[:, 0], both.iloc[:, 1]),
        "players": len(both),
    }
    return result


def player_columns(df: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    """The columns a hypothesis may use, for players with 500 CM receptions."""
    cm = df[df["group"] == "CM"].assign(wide=(df["zone"] // 2) % 3 != 1)
    columns = cm.groupby(["player_id", "team_id"]).agg(
        receptions=("match_id", "size"),
        matches=("match_id", "nunique"),
        pressed_share=("pressed", "mean"),
        mean_x=("x", "mean"),
        wide_share=("wide", "mean"),
        xg_rate=("xg_30_kept", "mean"),
        indirect_15=("indirect_15", "mean"),
    )
    columns["receptions_per_match"] = columns["receptions"] / columns["matches"]
    # Q1 values are league mean + edge, so they rank players exactly as the edge does
    edges = players.set_index(["player_id", "team_id"])[TRAITS]
    return columns.join(edges, how="inner")


def holm(p_values: list[float]) -> list[float]:
    order = np.argsort(p_values)
    adjusted = np.empty(len(p_values))
    highest = 0
    for rank, i in enumerate(order):
        highest = max(highest, min(1, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = highest
    return adjusted.tolist()


def test_hypotheses(columns: pd.DataFrame, hypotheses: list[dict]) -> list[dict]:
    results = []
    for h in hypotheses:
        pair = columns[[h["x"], h["y"]]].dropna()
        rho, p = stats.spearmanr(pair[h["x"]], pair[h["y"]])
        results.append({**h, "players": len(pair), "rho": float(rho), "p": float(p)})
    for result, adjusted in zip(results, holm([r["p"] for r in results]), strict=True):
        predicted = result["rho"] > 0 if result["direction"] == "+" else result["rho"] < 0
        result["p_adjusted"] = adjusted
        result["passed"] = bool(predicted and adjusted < 0.05)
    return results


def hypotheses_for(league: str, leagues: dict) -> list[dict]:
    """All of them on `dev`; elsewhere only those that passed on `dev`."""
    if not HYPOTHESES_FILE.exists():
        return []
    if leagues[league].get("role") == "dev":
        return json.loads(HYPOTHESES_FILE.read_text(encoding="utf-8"))["hypotheses"]
    dev = next(key for key, settings in leagues.items() if settings.get("role") == "dev")
    path = RESULTS_DIR / f"{dev}_summary.json"
    if not path.exists():
        raise load.LoadError(f"Run the dev league first: python -m metres run --league {dev}")
    tested = json.loads(path.read_text(encoding="utf-8"))["hypotheses"]
    return [{k: h[k] for k in ("x", "y", "direction", "reason")} for h in tested if h["passed"]]


# ---- the run command ----


def facts(summary: dict) -> dict:
    """The verdicts and their numbers: all the AI summary gets."""
    return {
        "league": summary["name"],
        "matches": summary["matches"],
        "midfielders": summary["q1"]["players"],
        "units": {
            "metres": "per 10 receptions",
            "losses_and_xg": "per 100 actions",
            "release_time": "seconds",
        },
        "rules": {
            "repeatable_from_correlation": 0.5,
            "weak_signal_from_correlation": 0.3,
            "interval_percent": 90,
            "quick_up_to_seconds": 1,
            "slow_over_seconds": 2,
            "forward_over_metres": 0,
            "long_over_metres": 20,
            "metres_counted_for_seconds": 15,
            "xg_counted_for_seconds": [15, 30],
        },
        "q1_repeatable": summary["q1"]["stability"],
        "q2_quick_minus_slow": summary["q2"]["quick_minus_slow"],
        "q2_same_pass_end_indirect_15": summary["q2"]["check_same_pass_end_indirect_15"],
        "q3_xg": summary["q3"]["verdicts"],
        "q3_check_losses_as_zero_xg": summary["q3"]["check_losses_as_zero"],
        "q3_disagreements": summary["q3"]["disagreements"],
        "hypotheses_tested": len(summary["hypotheses"]),
    }


def write_json(path, value) -> None:
    content = json.dumps(value, indent=1, ensure_ascii=False) + "\n"
    path.write_text(content, encoding="utf-8", newline="\n")


def method_tagged() -> bool:
    found = subprocess.run(
        ["git", "tag", "--list", METHOD_TAG], cwd=load.ROOT, capture_output=True, text=True
    )
    return found.stdout.strip() == METHOD_TAG


def read_league(engine: Engine, league: str):
    params = {"league": league}
    with engine.connect() as conn:
        rows = pd.read_sql(text(ROWS_SQL), conn, params=params)
        shots = pd.read_sql(text(SHOTS_SQL), conn, params=params)
        players = pd.read_sql(text("select player_id, player_name as player from players"), conn)
        teams = pd.read_sql(text("select team_id, team_name as team from teams"), conn)
    names = (
        rows[["player_id", "team_id"]]
        .drop_duplicates()
        .merge(players, on="player_id")
        .merge(teams, on="team_id")
    )
    return rows, shots, names


def plain(value):
    """For JSON: numpy numbers become Python numbers, missing values become null."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return None if np.isnan(value) else round(value, 4)
    return value


def run(league: str, engine: Engine | None = None) -> str:
    leagues = load.read_leagues()
    settings = load.read_leagues(league)[league]
    summary_path = RESULTS_DIR / f"{league}_summary.json"
    if settings.get("role") == "holdout" and not summary_path.exists() and not method_tagged():
        raise load.LoadError(
            f"{league} is the holdout league: commit the method and tag it {METHOD_TAG} first."
        )
    hypotheses = hypotheses_for(league, leagues)

    rows, shots, names = read_league(engine or load.connect(), league)
    if rows.empty:
        raise load.LoadError(f"No data. Run: python -m metres load --league {league}")
    df = prepare(rows)

    players, q1 = question_1(df, names)
    summary = {
        "league": league,
        "name": settings["name"],
        "matches": df["match_id"].nunique(),
        "q1": q1,
        "q2": question_2(df),
        "q3": question_3(df),
        "q4": question_4(df),
        "time_to_shot": time_to_shot(df, shots),
        "hypotheses": test_hypotheses(player_columns(df, players), hypotheses)
        if hypotheses
        else [],
    }
    if settings.get("role") == "dev":
        summary["extra_checks"] = extra_checks(df)

    RESULTS_DIR.mkdir(exist_ok=True)
    players.to_csv(
        RESULTS_DIR / f"{league}_players.csv",
        index=False,
        float_format="%.4f",
        lineterminator="\n",
    )
    summary = plain(summary)
    write_json(summary_path, summary)
    if settings.get("role") == "holdout":
        write_json(RESULTS_DIR / "facts.json", facts(summary))
        charts.draw(summary, players, RESULTS_DIR)
    next_step = (
        "python -m metres findings"
        if settings.get("role") != "dev"
        else f"commit, tag {METHOD_TAG}, then run the holdout league"
    )
    return (
        f"Ran {settings['name']}: {len(players)} midfielders, "
        f"{len(summary['hypotheses'])} hypotheses tested, wrote results/{league}_players.csv "
        f"and results/{league}_summary.json. Next: {next_step}"
    )
