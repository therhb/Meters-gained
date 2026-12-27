"""The findings page for scouts, built from the result files alone. No database, no AI.
The PDF is the same page printed by Edge or Chrome, if one is installed.

Every verdict has its own sentence template and the code picks it. The wording rules (allowed
words, word limit, numbers per paragraph) are checked in tests/test_findings.py.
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

# ---- sentence templates, one per verdict ----

ANSWER_SPEED = {
    "lower": "Yes: the team got less far after quick passes.",
    "higher": "Yes: the team got further after quick passes.",
    NO_DIFFERENCE: "We cannot tell whether speed matters.",
}
ANSWER_REPEAT = {
    "repeatable": "Players repeat their own metres across the season.",
    "weak signal": "A midfielder's own metres probably repeat, but only loosely.",
    "not repeatable": "A midfielder's own metres do not repeat through the season.",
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
XG = "xG, the chance that a shot becomes a goal"
SPEED_XG = {
    "higher": f"Chances ({XG}) were clearly higher after quick balls.",
    "lower": f"Chances ({XG}) were clearly lower after quick balls.",
    NO_DIFFERENCE: f"We found no detectable difference in chances ({XG}).",
}
SPEED_XG_WORD = {"higher": "clearly higher", "lower": "clearly lower", NO_DIFFERENCE: NO_DIFFERENCE}
CHANCES_ALL = {
    "higher": "<b>Yes, clearly:</b> moving the ball forward, above all over 20 metres, was "
    "followed by more xG.",
    "lower": "<b>No:</b> moving the ball forward, even over 20 metres, was clearly followed "
    "by less xG.",
    NO_DIFFERENCE: "<b>We cannot tell</b> whether moving the ball forward, even over 20 metres, "
    "changes xG.",
}
CHANCES_WORD = {"higher": "clearly more", "lower": "clearly less", NO_DIFFERENCE: "we cannot tell"}
USE = {
    "repeatable": "Use these figures to choose whom to watch on video. Judge options and "
    "decisions there.",
    "weak signal": "Use these figures only as a loose first list for video. Let the video "
    "decide who really moves the ball forward.",
    "not repeatable": "Direct metres should not be used to choose players. Judge how a "
    "midfielder moves the ball on video.",
}


def whole(value: float) -> str:
    return str(int(round(value)))  # int() also turns "-0" into "0"


def speed_xg(q2: dict) -> str:
    """The xG verdict of quick against slow, after 15 and 30 seconds."""
    short, long = (q2["quick_minus_slow"][f"xg_{s}"]["verdict"] for s in (15, 30))
    if short == long:
        return SPEED_XG[short]
    return (
        f"Chances ({XG}) after quick balls: {SPEED_XG_WORD[short]} after 15 seconds, "
        f"{SPEED_XG_WORD[long]} after 30."
    )


def chances(q3: dict) -> list[str]:
    """The verdict part of "Do metres bring chances?", as one or two paragraphs."""
    verdicts = q3["verdicts"]
    found = {verdicts[t][side]["verdict"] for t in verdicts for side in ("forward", "over_20")}
    if len(found) == 1:
        return [CHANCES_ALL[found.pop()]]

    def words(side):
        short, long = (verdicts[t][side]["verdict"] for t in ("xg_15", "xg_30"))
        if short == long:
            return CHANCES_WORD[short]
        return f"{CHANCES_WORD[short]} after 15 seconds, {CHANCES_WORD[long]} after 30"

    return [
        f"<b>It depends.</b> For xG, forward against square or back: {words('forward')}.",
        f"Over 20 metres against shorter gains: {words('over_20')}.",
    ]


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
                "total": whole(b["total_15"]["value"]),
                "lost": whole(b["lost"]["value"]),
            }
        )
    alt = "Metres gained by release time. " + " ".join(
        f"{r['label']}: total {r['total']}, lost {r['lost']} in 100." for r in rows
    )
    return {"rows": rows, "alt": alt}


def halves(players: list[dict]) -> dict:
    """The 5 highest and 5 lowest of the first half; the second half is the check."""
    ordered = sorted(players, key=lambda p: p["first"], reverse=True)
    highest, rest = ordered[:TOP], ordered[TOP:]
    groups = [("Highest in the first half", highest), ("Lowest in the first half", rest[-TOP:])]
    values = [p[half] for _, group in groups for p in group for half in ("first", "second")]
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
                    "first": whole(p["first"]),
                    "second": whole(p["second"]),
                    "ring": place(p["first"]),
                    "dot": place(p["second"]),
                }
                for p in group
            ],
        }
        for title, group in groups
        if group
    ]
    alt = "Direct metres per 10 receptions, first and second half of the season. " + " ".join(
        f"{r['player']}: {r['first']} then {r['second']}." for g in shown for r in g["rows"]
    )
    return {"groups": shown, "low": whole(low), "high": whole(high), "alt": alt}


def standouts(players: pd.DataFrame, table: pd.DataFrame) -> list[dict]:
    """Two groups by direct metres after allowing for team style: the highest in the league,
    then the next highest from clubs outside the top of the final table.
    """
    # lost is reversed, so that higher means fewer losses
    keeps = (
        100 * (players["lost"].rank(method="min", ascending=False) - 1) / players["lost"].count()
    )

    def percentile(value):
        return None if pd.isna(value) else min(int(round(value)), 99)

    def row(i, p):
        return {
            "player": p["player"],
            "team": p["team"],
            "percentiles": [
                percentile(p["pass_m_percentile"]),
                percentile(p["carry_m_percentile"]),
                percentile(keeps[i]),
            ],
            "release": "-" if pd.isna(p["release_time"]) else f"{p['release_time']:.1f}",
        }

    # a player with two clubs counts once, for the one with more receptions
    once = players.sort_values("n", ascending=False, kind="stable").drop_duplicates("player_id")
    highest = once.nlargest(TOP, "direct_m")
    top_clubs = set(table.nsmallest(TOP_CLUBS, "position")["team_id"])
    others = once[~once["team_id"].isin(top_clubs) & ~once.index.isin(highest.index)]
    return [
        {"title": title, "rows": [row(i, p) for i, p in group.iterrows()]}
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
  .bar { display: block; height: 4px; margin-top: 4px; background: var(--line); }
  .bar i { display: block; height: 100%; background: var(--blue); }
  .credit { margin-top: 28px; border-top: 1px solid var(--line); padding-top: 12px;
            font-size: 14px; }
  .credit img { display: block; width: 180px; height: auto; margin-bottom: 8px; }
  @media (min-width: 700px) {
    .pair { display: grid; grid-template-columns: 1fr 1fr; column-gap: 28px; }
  }
  @media print {
    @page { size: A4; margin: 11mm 14mm; }
    body { font-size: 12.5px; line-height: 1.35; }
    main { max-width: none; padding: 0; }
    h1 { font-size: 21px; margin-bottom: 8px; }
    h2 { font-size: 15px; margin: 13px 0 5px; }
    .answer { font-size: 14px; }
    svg { max-width: 300px; }
    .download { display: none; }
    th, td { padding: 3px; }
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
    .credit { margin-top: 16px; }
  }
</style>
</head>
<body>
<main>

<header>
  <p class="download"><a href="{{ pdf_name }}">Download PDF</a></p>
  <p class="kicker">Key findings: {{ name }}</p>
  <h1>How much ground does a midfielder gain, and does speed matter?</h1>
  <p class="answer"><b>{{ answer }}</b> {{ answer_repeat }}</p>
</header>

<section>
  <h2>What we counted</h2>
  <p>We followed every ball central midfielders received in the first 70 metres.</p>
  <figure>
    <svg viewBox="0 0 340 232" role="img" aria-label="Drawing of a pitch. A midfielder receives
      the ball near the own box and passes it to the halfway line: direct metres. A teammate
      runs on with it: indirect metres. A clock shows 15 seconds from receiving the ball.">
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
        <text x="100" y="82" font-weight="600">direct metres</text>
        <text x="234" y="121" font-weight="600">indirect metres</text>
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
  <h2>Does it matter how fast they play?</h2>
  <p>{{ release_sentence }}</p>
  <p>{{ speed_xg }}</p>
  <p>Players with more space can wait longer.</p>
  <figure class="release" role="img" aria-label="{{ release.alt }}">
    <div class="legend">
      <span><i class="key direct"></i>Direct metres</span>
      <span><i class="key indirect"></i>Indirect metres</span>
      <span>per 10 receptions with a pass, after 15 s</span>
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

<section>
  <h2>Do players repeat it?</h2>
  <p>Chosen on the first half; the second checks them. Adjusted for position and team
    style.</p>
  <figure class="halves" role="img" aria-label="{{ halves.alt }}">
    <div class="legend">
      <span><i class="key ring"></i>First half of the season</span>
      <span><i class="key dot"></i>Second half</span>
      <span>Direct metres per 10 receptions</span>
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
<section class="new-page">
  <h2>Who stands out</h2>
  <p>Percentile 90 means higher than 90 out of 100 midfielders compared. Fewer
    losses rank higher. The lower group skips top-five clubs.</p>
  <table>
    <tr><th>Player</th><th>By pass</th><th>By carry</th><th>Keeps the ball</th>
      <th>Release time, s</th></tr>
    {% for group in standouts %}
    <tr><th class="group" colspan="5">{{ group.title }}</th></tr>
    {% for row in group.rows %}
    <tr>
      <td>{{ row.player }}<small>{{ row.team }}</small></td>
      {% for p in row.percentiles %}
      <td>{{ p }}<span class="bar"><i style="width:{{ p }}%"></i></span></td>
      {% endfor %}
      <td>{{ row.release }}</td>
    </tr>
    {% endfor %}
    {% endfor %}
  </table>
  <p><a href="{{ players_url }}">All midfielders (CSV)</a></p>
</section>
{% endif %}

<section{% if not standouts %} class="new-page"{% endif %}>
  <h2>Do metres bring chances?</h2>
  {% for sentence in chances %}
  <p>{{ sentence }}</p>
  {% endfor %}
  <p>xG per hundred kept balls within 15 seconds: {{ long.xg_15 }} after long gains,
    {{ back.xg_15 }} after square or back.</p>
  <p>Within 30 seconds: {{ long.xg_30 }} and {{ back.xg_30 }}.</p>
  <p>By then, long gains lost the ball in {{ long.loss_15 }} and {{ long.loss_30 }} per
    hundred.</p>
  {% if disagreement %}
  <p><b>Take care:</b> counting lost balls too changes part of this.</p>
  {% endif %}
</section>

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
    league: str,
    pdf_name: str = PDF_NAME,
) -> str:
    q1, q2, q3 = summary["q1"], summary["q2"], summary["q3"]
    speed = q2["quick_minus_slow"]["total_15"]["verdict"]
    direct = q1["stability"]["direct_m"]
    repeat = direct["verdict"]
    longest = next(row for row in q3["table"] if row["bin"] == metric.METRE_BINS[-1])
    long = {f"xg_{s}": f"{longest[f'xg_{s}']['value']:.1f}" for s in (15, 30)}
    long |= {f"loss_{s}": whole(longest[f"loss_{s}"]["value"]) for s in (15, 30)}
    backwards = next(row for row in q3["table"] if row["bin"] == metric.METRE_BINS[0])
    back = {f"xg_{s}": f"{backwards[f'xg_{s}']['value']:.1f}" for s in (15, 30)}
    logo = base64.b64encode(LOGO_FILE.read_bytes()).decode("ascii")
    r = direct["correlation"]

    environment = Environment(autoescape=True, trim_blocks=True, lstrip_blocks=True)
    return environment.from_string(TEMPLATE).render(
        name=summary["name"],
        answer=ANSWER_SPEED[speed],
        answer_repeat=ANSWER_REPEAT[repeat],
        release_sentence=Markup(RELEASE[speed]),
        speed_xg=speed_xg(q2),
        release=bars(q2["bins"]),
        halves=halves(q1["halves_direct_m"]),
        repeat_box=REPEAT_BOX[repeat],
        correlation="not available" if r is None else f"{r:.2f}",
        compared=direct["players"],
        # names would mean little if the trait does not repeat
        standouts=standouts(players, table) if repeat != "not repeatable" else [],
        chances=[Markup(sentence) for sentence in chances(q3)],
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
    if not summary_path.exists() or not players_path.exists():
        raise load.LoadError(f"No results. Run: python -m metres run --league {league}")
    if not table_path.exists():
        raise load.LoadError(f"No final table. Run: python -m metres load --league {league}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    players = pd.read_csv(players_path, encoding="utf-8")
    table = pd.read_csv(table_path, encoding="utf-8")

    if league == holdout:
        path, pdf = PAGE_FILE, PAGE_FILE.parent / PDF_NAME
    else:
        path = metric.RESULTS_DIR / f"{league}_findings.html"
        pdf = path.with_suffix(".pdf")
    path.parent.mkdir(exist_ok=True)
    html = render(summary, players, table, league, pdf.name)
    path.write_text(html, encoding="utf-8", newline="\n")
    written = f"{path.parent.name}/{path.name}"
    skipped = write_pdf(path, pdf)
    if skipped:
        done = f"Wrote {written} for {summary['name']}, PDF skipped: {skipped}."
    else:
        done = f"Wrote {written} and {pdf.parent.name}/{pdf.name} for {summary['name']}."
    return f"{done} Next: open {written} in a browser"
