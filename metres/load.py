"""Download StatsBomb Open Data and keep only the typed columns of sql/schema.sql."""

import csv
import gzip
import http.client
import json
import os
import time
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import OperationalError

ROOT = Path(__file__).resolve().parents[1]
LEAGUES_FILE = ROOT / "leagues.toml"
SCHEMA_FILE = ROOT / "sql" / "schema.sql"
VIEWS_FILE = ROOT / "sql" / "views.sql"
RESULTS_DIR = ROOT / "results"
BASE_URL = "https://raw.githubusercontent.com/statsbomb/open-data/master/data/"
DEFAULT_DATABASE_URL = "postgresql+psycopg://metres:metres@localhost:5432/metres"
WORKERS = 8
ATTEMPTS = 5

EVENT_COLUMNS = (
    "match_id, idx, period, ts, possession, possession_team_id, type, player_id, team_id, "
    "position, x, y, end_x, end_y, under_pressure, outcome, xg, shot_type"
)


class LoadError(Exception):
    """A problem to show to the user as one message."""


def read_leagues(league: str | None = None) -> dict[str, dict]:
    leagues = tomllib.loads(LEAGUES_FILE.read_text(encoding="utf-8"))
    if league is None:
        return leagues
    if league not in leagues:
        raise LoadError(f"Unknown league '{league}'. Known in leagues.toml: {', '.join(leagues)}.")
    return {league: leagues[league]}


def fetch(path: str):
    """One JSON file from the source, retried with a growing pause."""
    request = urllib.request.Request(BASE_URL + path, headers={"Accept-Encoding": "gzip"})
    for attempt in range(ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
            return json.loads(body)
        # HTTPException: a download cut off half way raises IncompleteRead, not OSError
        except (OSError, EOFError, ValueError, http.client.HTTPException) as error:
            if attempt == ATTEMPTS - 1:
                raise LoadError(f"Download failed for {path}: {error}") from error
            time.sleep(2**attempt)


def to_metres(point: list[float] | None) -> tuple[float | None, float | None]:
    """Source grid is 120 x 80; the pitch used everywhere else is 105 x 68 m."""
    if point is None:
        return None, None
    return point[0] * 105 / 120, point[1] * 68 / 80


def seconds(timestamp: str) -> float:
    """'00:12:03.456' -> 723.456. The source clock restarts in every period."""
    hours, minutes, secs = timestamp.split(":")
    return round(int(hours) * 3600 + int(minutes) * 60 + float(secs), 3)


def event_row(match_id: int, event: dict) -> tuple:
    kind = event["type"]["name"]
    detail = event.get(
        {"Pass": "pass", "Carry": "carry", "Shot": "shot", "Ball Receipt*": "ball_receipt"}.get(
            kind
        ),
        {},
    )
    outcome = detail.get("outcome", {}).get("name")  # a completed pass has none
    shot = detail if kind == "Shot" else {}
    return (
        match_id,
        event["index"],
        event["period"],
        seconds(event["timestamp"]),
        event["possession"],
        event["possession_team"]["id"],
        kind,
        event.get("player", {}).get("id"),
        event["team"]["id"],
        event.get("position", {}).get("name"),  # per event: it can change during a match
        *to_metres(event.get("location")),
        *to_metres(detail.get("end_location")),
        event.get("under_pressure", False),
        outcome,
        shot.get("statsbomb_xg"),
        shot.get("type", {}).get("name"),
    )


def player_names(lineups: list[dict]) -> dict[int, str]:
    """Nickname first: full legal names can point to the wrong player."""
    return {
        p["player_id"]: p.get("player_nickname") or p["player_name"]
        for team in lineups
        for p in team["lineup"]
    }


def load_match(engine: Engine, league: str, match: dict) -> int:
    """Download one match and write it in one transaction. Returns the number of events."""
    match_id = match["match_id"]
    events = fetch(f"events/{match_id}.json")
    lineups = fetch(f"lineups/{match_id}.json")
    rows = [event_row(match_id, e) for e in events]
    teams = {t["team_id"]: t["team_name"] for t in lineups}
    players = player_names(lineups)

    with engine.begin() as conn:
        conn.execute(
            text("insert into matches values (:m, :w, :l)"),
            {"m": match_id, "w": match["match_week"], "l": league},
        )
        with conn.connection.cursor() as cursor:
            with cursor.copy(f"copy events ({EVENT_COLUMNS}) from stdin") as copy:
                for row in rows:
                    copy.write_row(row)
        # Sorted ids, so parallel matches take the row locks in the same order.
        conn.execute(
            text("insert into teams values (:i, :n) on conflict do nothing"),
            [{"i": i, "n": n} for i, n in sorted(teams.items())],
        )
        conn.execute(
            text("insert into players values (:i, :n) on conflict do nothing"),
            [{"i": i, "n": n} for i, n in sorted(players.items())],
        )
    return len(rows)


def final_table(matches: list[dict]) -> list[dict]:
    """League table from the match scores. Teams level on points are separated by their
    matches against each other (points, goal difference), then by all goals.
    """
    games = [
        (m["home_team"]["home_team_id"], m["away_team"]["away_team_id"],
         m["home_score"], m["away_score"])
        for m in matches
    ]  # fmt: skip
    names = {m["home_team"]["home_team_id"]: m["home_team"]["home_team_name"] for m in matches}
    names |= {m["away_team"]["away_team_id"]: m["away_team"]["away_team_name"] for m in matches}

    def record(team, among):
        scores = [(f, a) for home, away, f, a in games if home == team and away in among]
        scores += [(a, f) for home, away, f, a in games if away == team and home in among]
        return {
            "played": len(scores),
            "points": sum(3 if f > a else int(f == a) for f, a in scores),
            "goals_for": sum(f for f, _ in scores),
            "goals_against": sum(a for _, a in scores),
        }

    overall = {team: record(team, names) for team in names}

    def key(team):
        level = {t for t in names if overall[t]["points"] == overall[team]["points"]}
        direct, total = record(team, level), overall[team]
        return (
            total["points"],
            direct["points"],
            direct["goals_for"] - direct["goals_against"],
            total["goals_for"] - total["goals_against"],
            total["goals_for"],
        )

    return [
        {"position": position, "team_id": team, "team": names[team], **overall[team]}
        for position, team in enumerate(sorted(names, key=key, reverse=True), 1)
    ]


def write_table(league: str, matches: list[dict]) -> None:
    rows = final_table(matches)
    RESULTS_DIR.mkdir(exist_ok=True)
    with (RESULTS_DIR / f"{league}_table.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def connect(url: str | None = None, wait: int = 30, **options) -> Engine:
    """Engine for a database that answers; a just started container needs a few seconds."""
    url = url or os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
    engine = create_engine(url, pool_size=WORKERS, **options)
    for second in range(wait):
        try:
            with engine.connect():
                return engine
        except OperationalError as error:
            if second == wait - 1:
                raise LoadError(
                    "Cannot reach the database. Start it with: docker compose up -d"
                ) from error
            time.sleep(1)


def create_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        if not inspect(conn).has_table("matches"):
            conn.exec_driver_sql(SCHEMA_FILE.read_text(encoding="utf-8"))


def create_views(engine: Engine) -> None:
    """Rebuild views.sql, so a database loaded earlier gets the current views and fresh touches."""
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "drop view if exists v_time_to_shot, v_metres, v_actions;"
            "drop function if exists ball_x;"
            "drop materialized view if exists touches"
        )
        conn.exec_driver_sql(VIEWS_FILE.read_text(encoding="utf-8"))
        conn.exec_driver_sql("analyze touches")  # ball_x needs the statistics for its index


def load_league(engine: Engine, key: str, league: dict) -> tuple[int, int]:
    """Load the matches that are not in the database yet. Returns (matches, events) added."""
    matches = fetch(f"matches/{league['competition_id']}/{league['season_id']}.json")
    write_table(key, matches)
    with engine.connect() as conn:
        done = set(conn.scalars(text("select match_id from matches")))
    todo = [m for m in matches if m["match_id"] not in done]

    events = 0
    failed = []
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(load_match, engine, key, m) for m in todo]
        for future in as_completed(futures):
            try:
                events += future.result()
            except LoadError as error:
                failed.append(str(error))
    if failed:
        raise LoadError(
            f"{key}: {len(failed)} of {len(todo)} matches not loaded, the rest are saved. "
            f"Run load again. First error: {failed[0]}"
        )
    return len(todo), events


def run(league: str | None = None, engine: Engine | None = None) -> str:
    leagues = read_leagues(league)  # fail on a wrong name before touching the database
    engine = engine or connect()
    create_tables(engine)
    matches = events = 0
    try:
        for key, settings in leagues.items():
            added = load_league(engine, key, settings)
            matches += added[0]
            events += added[1]
    finally:
        create_views(engine)  # also after a failure: the saved matches need their derived data
    next_league = league or next(iter(leagues))
    return (
        f"Loaded {matches} new matches ({events} events) from {', '.join(leagues)}. "
        f"Next: python -m metres run --league {next_league}"
    )
