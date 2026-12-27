"""The findings page for scouts, built from the result files alone. No database.
The PDF is the same page printed by Edge or Chrome, if one is installed.

Every verdict has its own sentence template and the code picks it. The wording rules (allowed
words, word limit) are checked in tests/test_findings.py. Metres are shown per reception; the
result files hold them per 10 receptions.
"""

import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pandas as pd
from jinja2 import Environment
from markupsafe import Markup

from metres import load, metric

PAGE_FILE = load.ROOT / "docs" / "index.html"
LOGO_FILE = load.ROOT / "results" / "statsbomb.svg"
# absolute: GitHub Pages serves docs/ only, so a relative link would not reach METHOD.md
REPO_URL = "https://github.com/therhb/Meters-gained/blob/main/"
METHOD_URL = REPO_URL + "METHOD.md"
PDF_NAME = "key-findings.pdf"
TOP = 5
TOP_CLUBS = 5
NO_DIFFERENCE = "no detectable difference"
# the player table, left to right
COLUMNS = ["direct_m", "pass_m", "carry_m", "indirect_15", "xg_30", "lost", "release_time"]

# ---- sentence templates, one per verdict ----

ANSWER_REPEAT = {
    "repeatable": "Players repeat it: their own metres hold from one half of the season to the "
    "other.",
    "weak signal": "Players repeat it only loosely from one half of the season to the other.",
    "not repeatable": "Players do not repeat their own metres through the season.",
}
# the headline answer on speed: metres first, then chances
SPEED_METRES = {
    "lower": "Quick passes went with fewer metres",
    "higher": "Quick passes went with more metres",
    NO_DIFFERENCE: "Quick passes went with no detectable difference in metres",
}
SPEED_CHANCES = {
    "higher": "more chances",
    "lower": "fewer chances",
    NO_DIFFERENCE: "we found no detectable difference in chances",
    "mixed": "mixed results for chances",
}
RELEASE = {
    "lower": "From similar places, balls released within 1 second were <b>clearly</b> followed "
    "by fewer metres than balls held over 2.",
    "higher": "From similar places, balls released within 1 second were <b>clearly</b> followed "
    "by more metres than balls held over 2.",
    NO_DIFFERENCE: "From similar places, <b>we cannot tell</b> whether balls released within "
    "1 second gain more metres than balls held over 2.",
}
REPEAT_BOX = {
    "repeatable": "Yes, players repeat it.",
    "weak signal": "Probably, but only loosely.",
    "not repeatable": "No, players do not repeat it.",
}
XG = "how likely a shot is to become a goal, added up over all shots"
SPEED_XG = {
    "higher": "Chances (xG) were clearly higher after quick balls.",
    "lower": "Chances (xG) were clearly lower after quick balls.",
    NO_DIFFERENCE: "We found no detectable difference in chances (xG).",
}
SPEED_XG_WORD = {"higher": "clearly higher", "lower": "clearly lower", NO_DIFFERENCE: NO_DIFFERENCE}
CHANCES_ALL = {
    "higher": "<b>Yes, clearly:</b> sending the ball forward, above all over 20 metres, was "
    "followed by more xG.",
    "lower": "<b>No:</b> sending the ball forward, even over 20 metres, was clearly followed "
    "by less xG.",
    NO_DIFFERENCE: "<b>We cannot tell</b> whether sending the ball forward, even over 20 metres, "
    "changes xG.",
}
# balls sent over 20 m forward against balls not sent forward, within 30 s
LOST_BALL = {
    "higher": "Within 30 seconds, balls sent over 20 metres forward were <b>clearly</b> lost more "
    "often than balls not sent forward: {long} against {back} in 100.",
    "lower": "Within 30 seconds, balls sent over 20 metres forward were <b>clearly</b> lost less "
    "often than balls not sent forward: {long} against {back} in 100.",
    NO_DIFFERENCE: "Lost within 30 seconds: {long} in 100 balls sent over 20 metres forward, "
    "{back} in 100 not sent forward; we cannot tell these apart.",
}
CHANCES_WORD = {"higher": "clearly more", "lower": "clearly less", NO_DIFFERENCE: "we cannot tell"}
USE = {
    "repeatable": "Use these figures to choose whom to watch on video. Judge options and "
    "decisions there.",
    "weak signal": "Use these figures only as a loose first list for video. Let the video "
    "decide who really moves the ball forward.",
    "not repeatable": "Own metres should not be used to choose players. Judge how a "
    "midfielder moves the ball on video.",
}


def whole(value: float) -> str:
    return str(int(round(value)))  # int() also turns "-0" into "0"


def one(value: float) -> str:
    """One decimal, or "-" for a missing value."""
    if value is None or pd.isna(value):
        return "-"
    return f"{round(value, 1) + 0.0:.1f}"  # + 0.0 turns -0.0 into 0.0


def answer_speed(q2: dict) -> str:
    """One sentence from the verdicts on metres and on xG after 15 and 30 seconds."""
    verdicts = q2["quick_minus_slow"]
    metres = verdicts["total_15"]["verdict"]
    short, long = (verdicts[f"xg_{s}"]["verdict"] for s in (15, 30))
    chances = short if short == long else "mixed"
    joiner = "and" if chances == metres else "but"
    return f"{SPEED_METRES[metres]}, {joiner} {SPEED_CHANCES[chances]}."


def speed_xg(q2: dict) -> str:
    """The xG verdict of quick against slow, after 15 and 30 seconds."""
    short, long = (q2["quick_minus_slow"][f"xg_{s}"]["verdict"] for s in (15, 30))
    if short == long:
        return SPEED_XG[short]
    return (
        f"Chances (xG) after quick balls: {SPEED_XG_WORD[short]} after 15 seconds, "
        f"{SPEED_XG_WORD[long]} after 30."
    )


def chances(q3: dict) -> str:
    """The verdict of "Do metres bring chances?" in one sentence."""
    verdicts = q3["verdicts"]
    found = {verdicts[t][side]["verdict"] for t in verdicts for side in ("forward", "over_20")}
    if len(found) == 1:
        return CHANCES_ALL[found.pop()]

    def words(side):
        short, long = (verdicts[t][side]["verdict"] for t in ("xg_15", "xg_30"))
        if short == long:
            return CHANCES_WORD[short]
        return f"{CHANCES_WORD[short]} after 15 seconds, {CHANCES_WORD[long]} after 30"

    return (
        f"<b>It depends.</b> For xG, forward against square or back: {words('forward')}; "
        f"over 20 metres against shorter distances: {words('over_20')}."
    )


# ---- chart data ----


def bars(bins: list[dict]) -> dict:
    """Stacked bars in percent of one common scale; negative parts grow left of zero."""
    parts = [[b["direct_m"]["value"], b["indirect_15"]["value"]] for b in bins]
    low = min(sum(min(v, 0) for v in row) for row in parts)
    high = max(sum(max(v, 0) for v in row) for row in parts)
    span = (high - low) or 1
    zero = -low / span * 100

    rows = []
    for b, values in zip(bins, parts, strict=True):
        right = left = zero
        segments = []
        for kind, value in zip(("direct", "indirect"), values, strict=True):
            width = abs(value) / span * 100
            if value >= 0:
                segments.append({"kind": kind, "left": right, "width": width})
                right += width
            else:
                left -= width
                segments.append({"kind": kind, "left": left, "width": width})
        rows.append(
            {
                "label": b["bin"],
                "segments": segments,
                "total": one(b["total_15"]["value"] / 10),
                "lost": whole(b["lost"]["value"]),
            }
        )
    alt = "Metres gained by release time. " + " ".join(
        f"{r['label']}: total {r['total']}, lost {r['lost']} in 100." for r in rows
    )
    return {"rows": rows, "alt": alt}


def gain_chart(table: list[dict]) -> dict:
    """xG per 100 attacks without a loss for each gain group, 15 s beside 30 s, in SVG units."""
    labels = ["0 or back", "0-5 m", "5-10 m", "10-20 m", "over 20 m"]
    values = [[row[f"xg_{s}"]["value"] for s in (15, 30)] for row in table]
    top = max(max(pair) for pair in values) or 1
    base, height = 148, 128
    groups = []
    for i, (label, pair) in enumerate(zip(labels, values, strict=True)):
        x = 68 * i + 6
        columns = [
            {
                "x": x + 28 * j,
                "y": base - height * value / top,
                "h": height * value / top,
                "value": one(value),
                "kind": kind,
            }
            for j, (kind, value) in enumerate(zip(("short", "long"), pair, strict=True))
        ]
        groups.append({"label": label, "middle": x + 27, "columns": columns})
    alt = (
        "xG per 100 attacks without a loss by how far forward he sent the ball, after 15 and "
        "after 30 seconds. "
        + " ".join(
            f"{g['label']}: {g['columns'][0]['value']} and {g['columns'][1]['value']}."
            for g in groups
        )
    )
    return {"groups": groups, "base": base, "alt": alt}


def halves(players: list[dict]) -> dict:
    """The 5 highest and 5 lowest of the first half; the second half is the check."""
    ordered = sorted(players, key=lambda p: p["first"], reverse=True)
    highest, rest = ordered[:TOP], ordered[TOP:]
    groups = [("Highest in the first half", highest), ("Lowest in the first half", rest[-TOP:])]
    values = [p[half] / 10 for _, group in groups for p in group for half in ("first", "second")]
    low = min([0, *values])
    high = max([*values, low + 1])

    def place(value):
        return (value - low) / (high - low) * 100

    shown = [
        {
            "title": title,
            "rows": [
                {
                    "player": p["player"],
                    "first": one(p["first"] / 10),
                    "second": one(p["second"] / 10),
                    "ring": place(p["first"] / 10),
                    "dot": place(p["second"] / 10),
                }
                for p in group
            ],
        }
        for title, group in groups
        if group
    ]
    alt = "Own metres per reception, first and second half of the season. " + " ".join(
        f"{r['player']}: {r['first']} then {r['second']}." for g in shown for r in g["rows"]
    )
    return {"groups": shown, "low": one(low), "high": one(high), "alt": alt}


def percentiles(values: pd.Series) -> pd.Series:
    """Out of 100 midfielders compared, how many have a lower value; as in metric.question_1."""
    return 100 * (values.rank(method="min") - 1) / values.count()


def standouts(players: pd.DataFrame, table: pd.DataFrame, display: dict) -> list[dict]:
    """Two groups by own metres per reception, after allowing for team style: the highest in the
    league, then the next highest from clubs outside the top of the final table.

    Each cell is a value and its percentile among all midfielders. A higher percentile is always
    better or faster, so losses and release time are ranked in reverse.
    """
    xg = {(p["player_id"], p["team_id"]): p["xg_30"] for p in display["players"]}
    keys = zip(players["player_id"], players["team_id"], strict=True)
    players = players.assign(xg_30=pd.Series([xg.get(k) for k in keys], players.index, float))
    ranked = {
        name: players[f"{name}_percentile"]
        for name in ("direct_m", "pass_m", "carry_m", "indirect_15")
    }
    ranked["xg_30"] = percentiles(players["xg_30"])
    ranked["lost"] = percentiles(-players["lost"])
    ranked["release_time"] = percentiles(-players["release_time"].astype(float))

    def cell(p, name):
        value = p[name] if name in ("xg_30", "lost", "release_time") else p[name] / 10
        rank = ranked[name][p.name]
        return one(value), None if pd.isna(rank) else min(int(round(rank)), 99)

    def row(p):
        return {
            "player": p["player"],
            "team": p["team"],
            "cells": [cell(p, name) for name in COLUMNS],
        }

    # a player with two clubs counts once, for the one with more receptions
    once = players.sort_values("n", ascending=False, kind="stable").drop_duplicates("player_id")
    highest = once.nlargest(TOP, "direct_m")
    top_clubs = set(table.nsmallest(TOP_CLUBS, "position")["team_id"])
    others = once[~once["team_id"].isin(top_clubs) & ~once.index.isin(highest.index)]
    return [
        {"title": title, "rows": [row(p) for _, p in group.iterrows()]}
        for title, group in (
            ("Highest in the league", highest),
            ("Highest outside the top five clubs", others.nlargest(TOP, "direct_m")),
        )
    ]


# ---- page ----

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Key findings</title>
<style>
  :root { --ink: #1f1f1e; --muted: #5f5e58; --line: #e4e3de; --blue: #1f63b5; --tint: #9cc3ef; }
  * { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  body { margin: 0; background: #fff; color: var(--ink);
         font: 16px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif; }
  main { max-width: 760px; margin: 0 auto; padding: 20px 16px 32px; }
  h1 { font-size: 26px; line-height: 1.2; margin: 4px 0 12px; }
  h2 { font-size: 19px; line-height: 1.25; margin: 28px 0 8px; }
  p { margin: 0 0 8px; }
  a { color: var(--blue); }
  .kicker { color: var(--muted); font-size: 14px; }
  .answer { font-size: 18px; }
  .figures { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 0 0 12px; }
  .figure { border-top: 3px solid var(--blue); padding-top: 6px; }
  .figure b { display: block; font-size: 30px; line-height: 1.1; white-space: nowrap; }
  .figure p { font-size: 13px; line-height: 1.3; color: var(--muted); margin: 2px 0 0; }
  .figure b small { font-size: 15px; font-weight: 400; color: var(--muted); }
  .download { font-size: 14px; text-align: right; margin: 0; }
  th.group { color: var(--ink); font-size: 13px; padding-top: 10px; }
  figure { margin: 8px 0 12px; font-size: 13px; line-height: 1.25; }
  svg { display: block; width: 100%; max-width: 520px; height: auto; margin: 0 auto; }
  svg text { font: 13px system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif;
             paint-order: stroke; stroke: #fff; stroke-width: 4px; }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-bottom: 6px; }
  .key { display: inline-block; width: 12px; height: 12px; margin-right: 5px;
         vertical-align: -1px; }
  .direct { background: var(--blue); }
  .indirect { background: var(--tint); }
  .row { display: grid; align-items: center; column-gap: 8px; padding: 3px 0; }
  .release .row { grid-template-columns: 6em 1fr 2.8em 2.8em; }
  .halves .row { grid-template-columns: 9.5em 1fr 1.8em 1.8em; }
  .head { color: var(--muted); font-size: 12px; align-items: end; }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  .track { position: relative; height: 16px; }
  .track span { position: absolute; top: 0; height: 100%; }
  .group { margin: 8px 0 2px; font-weight: 600; }
  .track .axis { left: 0; right: 0; top: 7px; height: 1px; background: var(--line); }
  .track .join { top: 7px; height: 2px; background: var(--muted); }
  .track .ring { width: 16px; height: 16px; margin-left: -8px; border-radius: 50%;
                 border: 3px solid var(--tint); }
  .track .dot { width: 8px; height: 8px; top: 4px; margin-left: -4px; border-radius: 50%;
                background: var(--blue); }
  .halves .track { margin: 0 8px; }
  .key.ring { border-radius: 50%; border: 3px solid var(--tint); width: 14px; height: 14px;
              vertical-align: -2px; }
  .key.dot { border-radius: 50%; background: var(--blue); width: 8px; height: 8px;
             vertical-align: 0; }
  .box { background: #eef5fd; border-left: 4px solid var(--blue); padding: 10px 12px; }
  .box p { margin: 0; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; line-height: 1.25; }
  th, td { padding: 6px 3px; border-bottom: 1px solid var(--line); text-align: left;
           vertical-align: top; }
  th { color: var(--muted); font-size: 12px; font-weight: 600; vertical-align: bottom; }
  td small { display: block; color: var(--muted); font-size: 12px; }
  td + td, th + th { text-align: right; font-variant-numeric: tabular-nums; }
  th.group { text-align: left; }
  .scroll { overflow-x: auto; margin-bottom: 8px; }
  .scroll table { min-width: 700px; }
  .players th + th, .players td + td { width: 10.6%; }
  .players td:first-child { white-space: nowrap; }
  tr.average td { background: #eef5fd; font-weight: 600; }
  .chart rect.short { fill: var(--tint); }
  .chart rect.long { fill: var(--blue); }
  .chart svg text { font-size: 12px; }
  .note { font-size: 13px; color: var(--muted); }
  .credit { margin-top: 28px; border-top: 1px solid var(--line); padding-top: 12px;
            font-size: 14px; }
  .credit img { display: block; width: 180px; height: auto; margin-bottom: 8px; }
  @media (min-width: 700px) {
    .pair { display: grid; grid-template-columns: 1fr 1fr; column-gap: 28px; }
    .figures { grid-template-columns: repeat(4, 1fr); }
  }
  @media print {
    @page { size: A4; margin: 11mm 14mm; }
    body { font-size: 12.5px; line-height: 1.35; }
    main { max-width: none; padding: 0; }
    h1 { font-size: 21px; margin-bottom: 8px; }
    h2 { font-size: 15px; margin: 10px 0 4px; }
    p { margin-bottom: 5px; }
    .answer { font-size: 14px; }
    svg { max-width: 246px; }
    svg text { font-size: 14px; }
    .chart svg { max-width: 290px; }
    .figures { grid-template-columns: repeat(4, 1fr); margin-bottom: 8px; }
    .figure b { font-size: 23px; }
    .figure p, .note { font-size: 11px; }
    .scroll { overflow: visible; }
    .scroll table { min-width: 0; font-size: 11.5px; }
    th { font-size: 10.5px; }
    td small { font-size: 10px; }
    th, td { padding: 2px 3px; line-height: 1.2; }
    .download { display: none; }
    th.group { padding-top: 6px; }
    figure { margin: 4px 0 8px; font-size: 11.5px; }
    .row { padding: 1.5px 0; }
    .track { height: 14px; }
    .track .ring { width: 14px; height: 14px; margin-left: -7px; }
    .track .axis, .track .join { top: 6px; }
    .track .dot { top: 3px; }
    .pair { display: grid; grid-template-columns: 1fr 1fr; column-gap: 24px; }
    .new-page { break-before: page; }
    .new-page h2 { margin-top: 0; }
    section, figure, table, tr { break-inside: avoid; }
    .credit { margin-top: 8px; padding-top: 6px; font-size: 11px; }
    .credit img { width: 130px; margin-bottom: 3px; }
  }
</style>
</head>
<body>
<main>

<header>
  <p class="download"><a href="{{ pdf_name }}">Download PDF</a></p>
  <p class="kicker">Key findings: {{ name }}</p>
  <h1>How many metres does a midfielder gain each time he gets the ball?</h1>
  <div class="figures">
    <div class="figure"><b>{{ average.direct_m }} m</b>
      <p>own metres per reception (league average)</p></div>
    <div class="figure"><b>{{ average.indirect_15 }} m</b>
      <p>added by teammates within 15 s</p></div>
    <div class="figure"><b>{{ average.total_15 }} m</b>
      <p>total</p></div>
    <div class="figure"><b>{{ long.xg_30 }} <small>vs.</small> {{ back.xg_30 }}</b>
      <p>expected goals (xG) from 100 attacks without a loss, within 30 s: when he sent the ball
        over 20 m forward vs. not forward at all</p></div>
  </div>
  <p class="answer">{{ answer_repeat }} {{ answer }}</p>
</header>

<section>
  <h2>What we counted</h2>
  <p>We followed every ball central midfielders received in the first 70 metres.</p>
  <p>Own metres come from his own pass or carry; teammates&#8217; metres are what the team adds
    next, before the opponent wins the ball.</p>
  <figure>
    <svg viewBox="0 0 340 232" role="img" aria-label="Drawing of a pitch. A midfielder receives
      the ball near the own box and passes it to the halfway line: own metres. A teammate
      runs on with it: teammates' metres. A clock shows 15 seconds from receiving the ball.">
      <g fill="none" stroke="#b9b8b1" stroke-width="1.5">
        <rect x="6" y="6" width="328" height="180"/>
        <line x1="170" y1="6" x2="170" y2="186"/>
        <circle cx="170" cy="96" r="27"/>
        <rect x="6" y="46" width="50" height="100"/>
        <rect x="284" y="46" width="50" height="100"/>
      </g>
      <line x1="76" y1="122" x2="161" y2="96" stroke="#1f63b5" stroke-width="5"/>
      <path d="M170 93 L156 90 L160 104 Z" fill="#1f63b5"/>
      <line x1="170" y1="93" x2="246" y2="69" stroke="#7fb0e8" stroke-width="5"
            stroke-dasharray="9 5"/>
      <path d="M256 66 L242 63 L246 77 Z" fill="#7fb0e8"/>
      <circle cx="72" cy="123" r="8" fill="#1f63b5"/>
      <circle cx="258" cy="65" r="8" fill="#fff" stroke="#1f63b5" stroke-width="3"/>
      <g fill="#1f1f1e" text-anchor="middle">
        <text x="100" y="149">receives</text>
        <text x="100" y="82" font-weight="600">own metres</text>
        <text x="224" y="136" font-weight="600">teammates&#8217; metres</text>
        <text x="244" y="43">teammate</text>
        <text x="92" y="175">attacking this way &#8594;</text>
      </g>
      <g fill="none" stroke="#1f1f1e" stroke-width="1.8">
        <circle cx="26" cy="210" r="11"/>
        <path d="M26 203 L26 210 L32 210"/>
      </g>
      <text x="45" y="215" fill="#1f1f1e">15 seconds from receiving the ball</text>
    </svg>
  </figure>
</section>

<section>
  <h2>Do metres bring chances?</h2>
  <p>We looked at the 15 and 30 seconds after he got the ball and left out attacks where the
    ball was lost. Expected goals (xG) is {{ xg }}.</p>
  <p>{{ chances }}</p>
  <figure class="chart">
    <div class="legend">
      <span><i class="key indirect"></i>Within 15 s</span>
      <span><i class="key direct"></i>Within 30 s</span>
      <span>xG per 100 attacks without a loss</span>
    </div>
    <svg viewBox="0 0 340 184" role="img" aria-label="{{ gains.alt }}">
      {% for group in gains.groups %}
      {% for c in group.columns %}
      <rect class="{{ c.kind }}" x="{{ c.x }}" y="{{ '%.1f'|format(c.y) }}" width="26"
        height="{{ '%.1f'|format(c.h) }}"/>
      <text x="{{ c.x + 13 }}" y="{{ '%.1f'|format(c.y - 4) }}" text-anchor="middle"
        fill="#1f1f1e">{{ c.value }}</text>
      {% endfor %}
      <text x="{{ group.middle }}" y="{{ gains.base + 15 }}" text-anchor="middle"
        fill="#5f5e58">{{ group.label }}</text>
      {% endfor %}
      <line x1="0" x2="340" y1="{{ gains.base }}" y2="{{ gains.base }}" stroke="#b9b8b1"/>
      <text x="170" y="181" text-anchor="middle"
        fill="#5f5e58">how far forward he sent the ball</text>
    </svg>
  </figure>
  <p>{{ lost_ball }}</p>
  {% if disagreement %}
  <p><b>Take care:</b> counting lost balls too changes part of this.</p>
  {% endif %}
</section>

<section>
  <h2>Does it matter how fast they play?</h2>
  <p>{{ release_sentence }}</p>
  <p>{{ speed_xg }}</p>
  <p>Players with more space can wait longer.</p>
  <figure class="release" role="img" aria-label="{{ release.alt }}">
    <div class="legend">
      <span><i class="key direct"></i>Own metres</span>
      <span><i class="key indirect"></i>Teammates&#8217; metres</span>
      <span>metres per reception with a pass, after 15 s</span>
    </div>
    <div class="row head">
      <span>Release time</span><span></span><span class="num">Total</span>
      <span class="num">Lost in 100</span>
    </div>
    {% for row in release.rows %}
    <div class="row">
      <span>{{ row.label }}</span>
      <span class="track">{% for s in row.segments %}<span class="{{ s.kind }}"
        style="left:{{ '%.2f'|format(s.left) }}%;width:{{ '%.2f'|format(s.width) }}%"></span>
      {%- endfor %}</span>
      <span class="num"><b>{{ row.total }}</b></span>
      <span class="num">{{ row.lost }}</span>
    </div>
    {% endfor %}
  </figure>
</section>

<section class="new-page">
  <h2>Do players repeat it?</h2>
  <p>Chosen on the first half; the second checks them. Adjusted for position and team
    style.</p>
  <figure class="halves" role="img" aria-label="{{ halves.alt }}">
    <div class="legend">
      <span><i class="key ring"></i>First half of the season</span>
      <span><i class="key dot"></i>Second half</span>
      <span>Own metres per reception</span>
    </div>
    <div class="row head">
      <span></span>
      <span style="display:flex;justify-content:space-between;margin:0 8px">
        <span>{{ halves.low }}</span><span>{{ halves.high }}</span></span>
      <span class="num">1st</span><span class="num">2nd</span>
    </div>
    {% for group in halves.groups %}
    <div class="group">{{ group.title }}</div>
    {% for row in group.rows %}
    <div class="row">
      <span>{{ row.player }}</span>
      <span class="track">
        <span class="axis"></span>
        <span class="join" style="left:{{ '%.2f'|format([row.ring, row.dot]|min) }}%;width:
          {{- '%.2f'|format((row.ring - row.dot)|abs) }}%"></span>
        <span class="ring" style="left:{{ '%.2f'|format(row.ring) }}%"></span>
        <span class="dot" style="left:{{ '%.2f'|format(row.dot) }}%"></span>
      </span>
      <span class="num">{{ row.first }}</span>
      <span class="num">{{ row.second }}</span>
    </div>
    {% endfor %}
    {% endfor %}
  </figure>
  <div class="box">
    <p><b>{{ repeat_box }}</b> Correlation between the halves: {{ correlation }} across
      {{ compared }} players (1 means the two halves match perfectly, 0 means no link at all).</p>
  </div>
</section>

{% if standouts %}
<section>
  <h2>Who stands out</h2>
  <p>Metres are per reception. Small grey numbers are percentiles: 90 means higher than 90 out of
    100 midfielders compared. For losses and release time, higher means fewer losses and a quicker
    pass. The lower group skips top-five clubs.</p>
  <div class="scroll">
  <table class="players">
    <tr><th>Player</th><th>Own metres</th><th>By pass</th><th>By carry</th>
      <th>Teammates&#8217; metres</th><th>xG, 30 s, per 100&nbsp;attacks</th>
      <th>Losses per&nbsp;100</th>
      <th>Release, s</th></tr>
    <tr class="average"><td>League average</td>
      {% for value in average_row %}
      <td>{{ value }}</td>
      {% endfor %}
    </tr>
    {% for group in standouts %}
    <tr><th class="group" colspan="8">{{ group.title }}</th></tr>
    {% for row in group.rows %}
    <tr>
      <td>{{ row.player }}<small>{{ row.team }}</small></td>
      {% for value, percentile in row.cells %}
      <td>{{ value }}{% if percentile is not none %}<small>{{ percentile }}</small>{% endif %}</td>
      {% endfor %}
    </tr>
    {% endfor %}
    {% endfor %}
  </table>
  </div>
  <p class="note">All columns except xG are adjusted for position and team style. xG counts attacks
    without a loss. Teammates&#8217; metres and xG depend on the whole team and do not repeat, so do
    not use them to compare players.</p>
  <p class="note"><a href="{{ players_url }}">All midfielders (CSV, per 10 receptions)</a></p>
</section>
{% endif %}

<div class="pair">
  <section>
    <h2>What this means</h2>
    <p>{{ use }}</p>
  </section>
  <section>
    <h2>What this does not tell you</h2>
    <p>It shows style, not quality. One season, no running data.</p>
  </section>
</div>

<footer class="credit">
  <img src="{{ logo }}" alt="StatsBomb">
  <p>Data: StatsBomb Open Data. <a href="{{ method_url }}">Method</a></p>
</footer>

</main>
</body>
</html>
"""


def render(
    summary: dict,
    players: pd.DataFrame,
    table: pd.DataFrame,
    display: dict,
    league: str,
    pdf_name: str = PDF_NAME,
) -> str:
    q1, q2, q3 = summary["q1"], summary["q2"], summary["q3"]
    speed = q2["quick_minus_slow"]["total_15"]["verdict"]
    direct = q1["stability"]["direct_m"]
    repeat = direct["verdict"]
    longest = next(row for row in q3["table"] if row["bin"] == metric.METRE_BINS[-1])
    long = {f"xg_{s}": one(longest[f"xg_{s}"]["value"]) for s in (15, 30)}
    long["loss_30"] = whole(longest["loss_30"]["value"])
    backwards = next(row for row in q3["table"] if row["bin"] == metric.METRE_BINS[0])
    back = {f"xg_{s}": one(backwards[f"xg_{s}"]["value"]) for s in (15, 30)}
    back["loss_30"] = whole(backwards["loss_30"]["value"])
    average = {name: one(value) for name, value in display["league_average"].items()}
    logo = base64.b64encode(LOGO_FILE.read_bytes()).decode("ascii")
    r = direct["correlation"]

    environment = Environment(autoescape=True, trim_blocks=True, lstrip_blocks=True)
    return environment.from_string(TEMPLATE).render(
        name=summary["name"],
        answer=answer_speed(q2),
        answer_repeat=ANSWER_REPEAT[repeat],
        release_sentence=Markup(RELEASE[speed]),
        speed_xg=speed_xg(q2),
        release=bars(q2["bins"]),
        halves=halves(q1["halves_direct_m"]),
        repeat_box=REPEAT_BOX[repeat],
        correlation="not available" if r is None else f"{r:.2f}",
        compared=direct["players"],
        # names would mean little if the trait does not repeat
        standouts=standouts(players, table, display) if repeat != "not repeatable" else [],
        chances=Markup(chances(q3)),
        lost_ball=Markup(LOST_BALL[q3["loss_30_over_20_minus_not_forward"]["verdict"]]).format(
            long=long["loss_30"], back=back["loss_30"]
        ),
        gains=gain_chart(q3["table"]),
        average=average,
        average_row=[average[name] for name in COLUMNS],
        xg=XG,
        long=long,
        back=back,
        pdf_name=pdf_name,
        players_url=f"{REPO_URL}results/{league}_players.csv",
        disagreement=bool(q3["disagreements"]),
        use=USE[repeat],
        logo=f"data:image/svg+xml;base64,{logo}",
        method_url=METHOD_URL,
    )


def find_browser() -> str | None:
    """Edge or Chrome already on this computer."""
    for name in ("msedge", "microsoft-edge", "google-chrome", "chrome", "chromium",
                 "chromium-browser"):  # fmt: skip
        if found := shutil.which(name):
            return found
    places = [
        Path(os.environ[variable]) / program
        for variable in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")
        if variable in os.environ
        for program in (
            "Microsoft/Edge/Application/msedge.exe",
            "Google/Chrome/Application/chrome.exe",
        )  # fmt: skip
    ]
    places += [
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ]
    return next((str(place) for place in places if place.is_file()), None)


def write_pdf(page: Path, pdf: Path) -> str | None:
    """Print the page to PDF. Returns why it was skipped, or None."""
    browser = find_browser()
    if browser is None:
        return "no Edge or Chrome found"
    # a fresh profile, so an open browser window does not take over the call
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        printed = Path(temporary) / pdf.name
        command = [
            browser,
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--user-data-dir={Path(temporary) / 'profile'}",
            f"--print-to-pdf={printed}",
            page.resolve().as_uri(),
        ]
        try:
            subprocess.run(command, capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as error:
            return f"the browser failed ({type(error).__name__})"
        if not printed.is_file():
            return "the browser wrote no file"
        shutil.move(printed, pdf)
    return None


def build(league: str | None = None) -> str:
    leagues = load.read_leagues()
    holdout = next(key for key, s in leagues.items() if s.get("role") == "holdout")
    league = league or holdout
    load.read_leagues(league)  # stops on an unknown league

    summary_path = metric.RESULTS_DIR / f"{league}_summary.json"
    players_path = metric.RESULTS_DIR / f"{league}_players.csv"
    table_path = metric.RESULTS_DIR / f"{league}_table.csv"
    display_path = metric.RESULTS_DIR / f"{league}_display.json"
    if not all(p.exists() for p in (summary_path, players_path, display_path)):
        raise load.LoadError(f"No results. Run: python -m metres run --league {league}")
    if not table_path.exists():
        raise load.LoadError(f"No final table. Run: python -m metres load --league {league}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    players = pd.read_csv(players_path, encoding="utf-8")
    table = pd.read_csv(table_path, encoding="utf-8")
    display = json.loads(display_path.read_text(encoding="utf-8"))

    if league == holdout:
        path, pdf = PAGE_FILE, PAGE_FILE.parent / PDF_NAME
    else:
        path = metric.RESULTS_DIR / f"{league}_findings.html"
        pdf = path.with_suffix(".pdf")
    path.parent.mkdir(exist_ok=True)
    html = render(summary, players, table, display, league, pdf.name)
    path.write_text(html, encoding="utf-8", newline="\n")
    written = f"{path.parent.name}/{path.name}"
    skipped = write_pdf(path, pdf)
    if skipped:
        done = f"Wrote {written} for {summary['name']}, PDF skipped: {skipped}."
    else:
        done = f"Wrote {written} and {pdf.parent.name}/{pdf.name} for {summary['name']}."
    return f"{done} Next: open {written} in a browser"
