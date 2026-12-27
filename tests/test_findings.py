"""The findings page on made-up results: language rules, word limit and every verdict variant."""

import os
import re
from html.parser import HTMLParser
from itertools import product

import pandas as pd
import pytest

from metres import findings, metric

MAX_WORDS = 461
NOT_ALLOWED = re.compile(
    r"\b(coefficients?|residuals?|regressions?|intervals?|significan\w*|samples?|holdout|"
    r"datasets?|metrics?|edges?|p-values?)\b",
    re.IGNORECASE,
)
EXPLAINED = {
    "correlation": "1 means the two halves match perfectly, 0 means no link at all",
    "percentiles?": "90 means higher than 90 out of 100 midfielders compared",
}
VERDICTS = ["higher", "lower", "no detectable difference"]
REPEAT = ["repeatable", "weak signal", "not repeatable"]
BLOCKS = {"p", "h1", "h2", "div", "section", "header", "footer", "main", "figure", "table"}
SKIPPED = {"style", "title", "svg", "figure", "table"}  # tables and chart labels


class Page(HTMLParser):
    """`paragraphs` is the running text; `everything` adds tables, charts and alt texts."""

    def __init__(self, html: str):
        super().__init__()
        self.paragraphs, self.everything, self.current, self.skipping = [], [], [], 0
        self.feed(html)
        self.close_paragraph()

    def close_paragraph(self):
        words = " ".join("".join(self.current).split())
        if words:
            self.paragraphs.append(words)
        self.current = []

    def handle_starttag(self, tag, attrs):
        self.everything += [v for k, v in attrs if k in ("alt", "aria-label")]
        if tag in BLOCKS:
            self.close_paragraph()
        self.skipping += tag in SKIPPED

    def handle_endtag(self, tag):
        if tag in BLOCKS:
            self.close_paragraph()
        self.skipping -= tag in SKIPPED

    def handle_data(self, data):
        if not self.skipping:
            self.current.append(data)
        self.everything.append(data)


def results(
    speed="lower",
    repeat="repeatable",
    q3=("higher",) * 4,
    disagree=False,
    xg=("higher", "lower"),
    lost="higher",
):
    """Made-up result files in the shape `run` writes them."""

    def number(value):
        return {"value": value, "lo": value - 1, "hi": value + 1}

    bins = [
        {
            "bin": label,
            "direct_m": number(-3.0 + 30 * i),
            "indirect_15": number(100.0 - 25 * i),  # the last one is negative
            "total_15": number(97.0 + 5 * i),
            "lost": number(12.3),
        }
        for i, label in enumerate(metric.RELEASE_BINS)
    ]
    forward_15, over_15, forward_30, over_30 = q3
    summary = {
        "name": "Made-up League 2015/16",
        "q1": {
            "stability": {"direct_m": {"correlation": 0.71, "players": 41, "verdict": repeat}},
            "halves_direct_m": [
                {"player": f"Player {i}", "first": 10.0 * i - 20, "second": 90.0 - 5 * i}
                for i in range(14)
            ],
        },
        "q2": {
            "quick_minus_slow": {
                "total_15": {"verdict": speed},
                "xg_15": {"verdict": xg[0]},
                "xg_30": {"verdict": xg[1]},
            },
            "bins": bins,
        },
        "q3": {
            "table": [
                {"bin": label, **{k: number(2.34) for k in ("xg_15", "xg_30")}}
                | {"loss_15": number(21.0), "loss_30": number(34.0)}
                for label in metric.METRE_BINS
            ],
            "verdicts": {
                "xg_15": {"forward": {"verdict": forward_15}, "over_20": {"verdict": over_15}},
                "xg_30": {"forward": {"verdict": forward_30}, "over_20": {"verdict": over_30}},
            },
            "disagreements": ["xg_15 forward"] if disagree else [],
            "loss_30_over_20_minus_not_forward": {"verdict": lost},
        },
    }
    players = pd.DataFrame(
        {
            "player": [f"Player {i}" for i in range(8)],
            "player_id": range(8),
            "team_id": 1,
            "team": "Reds",
            "n": 600,
            "direct_m": range(8),
            "pass_m_percentile": [0, 10, 20, 30, 40, 50, 60, 100],
            "carry_m_percentile": [5] * 8,
            "indirect_15_percentile": [50] * 8,
            "lost": range(8),
            "release_time": [1.25] * 7 + [None],
        }
    )
    players["direct_m_percentile"] = players["pass_m_percentile"]
    for name in ("pass_m", "carry_m", "indirect_15"):
        players[name] = 10.0
    table = pd.DataFrame({"position": range(1, 9), "team_id": range(1, 9)})
    average = ("direct_m", "pass_m", "carry_m", "indirect_15", "total_15", "release_time")
    display = {
        "league_average": {name: 3.96 for name in average} | {"xg_30": 1.7, "lost": 12.7},
        "players": [{"player_id": i, "team_id": 1, "xg_30": 2.0} for i in range(8)],
    }
    return summary, players, table, display, "made-up"


def check_language(html: str) -> None:
    page = Page(html)
    text = " ".join(page.paragraphs)
    assert len(text.split()) <= MAX_WORDS, f"{len(text.split())} words"

    banned = NOT_ALLOWED.search(" ".join(page.everything))
    assert not banned, f"not allowed: {banned.group()}"

    old_names = re.search(r"\b(in)?direct\b|kept balls", " ".join(
        x for x in page.everything if "{" not in x  # not the style sheet
    ), re.IGNORECASE)  # fmt: skip
    assert not old_names, f"old wording: {old_names.group()}"
    assert findings.XG in text, "xG is not explained"

    sentences = [s for p in page.paragraphs for s in re.split(r"(?<=[.!?])\s+", p)]
    for word, explanation in EXPLAINED.items():
        using = [s for s in sentences if re.search(rf"\b{word}\b", s, re.IGNORECASE)]
        if using:
            assert explanation in using[0], f"{word} is not explained at first use: {using[0]}"


@pytest.mark.parametrize("speed, repeat, disagree", product(VERDICTS, REPEAT, [False, True]))
def test_speed_and_repeat_variants_render_within_the_rules(speed, repeat, disagree):
    html = findings.render(*results(speed, repeat, disagree=disagree))
    check_language(html)
    assert findings.SPEED_METRES[speed] in " ".join(Page(html).paragraphs)
    assert ("Who stands out" in html) == (repeat != "not repeatable")
    assert ("should not be used to choose players" in html) == (repeat == "not repeatable")
    assert ("Take care" in html) == disagree


@pytest.mark.parametrize("q3", product(VERDICTS, repeat=4))
def test_every_chances_variant_renders_within_the_rules(q3):
    for disagree in (False, True):
        check_language(findings.render(*results(q3=q3, disagree=disagree)))


@pytest.mark.parametrize("xg", product(VERDICTS, repeat=2))
def test_every_speed_xg_verdict_renders_within_the_rules(xg):
    html = findings.render(*results(xg=xg))
    check_language(html)
    assert findings.speed_xg(results(xg=xg)[0]["q2"]) in Page(html).paragraphs
    if xg == ("no detectable difference",) * 2:
        assert "We found no detectable difference in chances (xG" in html


@pytest.mark.parametrize(
    "speed, xg, sentence",
    [
        ("lower", ("no detectable difference",) * 2,
         "Quick passes went with fewer metres, but we found no detectable difference in chances."),
        ("lower", ("lower", "lower"), "Quick passes went with fewer metres, and fewer chances."),
        ("higher", ("lower", "higher"),
         "Quick passes went with more metres, but mixed results for chances."),
    ],
)  # fmt: skip
def test_the_speed_answer_follows_the_verdicts(speed, xg, sentence):
    made_up = results(speed, xg=xg)
    assert findings.answer_speed(made_up[0]["q2"]) == sentence
    check_language(findings.render(*made_up))


@pytest.mark.parametrize(
    "lost, words",
    [
        ("higher", "balls sent over 20 metres forward were clearly lost more often"),
        ("lower", "balls sent over 20 metres forward were clearly lost less often"),
        ("no detectable difference", "we cannot tell these apart"),
    ],
)
def test_the_lost_ball_sentence_follows_the_interval(lost, words):
    html = findings.render(*results(lost=lost))
    check_language(html)
    assert words in " ".join(Page(html).paragraphs)
    assert "how far forward he sent the ball</text>" in html


def test_the_time_windows_and_the_fourth_figure_are_worded_as_agreed():
    text = " ".join(Page(findings.render(*results())).paragraphs)
    assert "We looked at the 15 and 30 seconds after he got the ball" in text
    assert (
        "expected goals (xG) from 100 attacks without a loss, within 30 s: when he sent the "
        "ball over 20 m forward vs. not forward at all"
    ) in text


def test_sections_come_in_order_and_the_page_is_self_contained():
    html = findings.render(*results())
    headings = re.findall(r"<h[12]>(.*?)</h[12]>", html)
    assert headings[0] == "How many metres does a midfielder gain each time he gets the ball?"
    assert headings[1:] == [
        "What we counted",
        "Do metres bring chances?",
        "Does it matter how fast they play?",
        "Do players repeat it?",
        "Who stands out",
        "What this means",
        "What this does not tell you",
    ]
    assert "<title>Key findings</title>" in html
    assert "<script" not in html and "<link" not in html
    assert 'src="data:image/svg+xml;base64,' in html


def test_halves_show_the_first_half_extremes_whatever_happens_later():
    shown = findings.halves(results()[0]["q1"]["halves_direct_m"])["groups"]
    highest, lowest = ([row["player"] for row in group["rows"]] for group in shown)
    assert highest == [f"Player {i}" for i in (13, 12, 11, 10, 9)]
    assert lowest == [f"Player {i}" for i in (4, 3, 2, 1, 0)]


def club_players():
    """Clubs 1 to 7 by position. Players 0-4 are the best; player 5 also played for club 6."""
    rows = [(i, 1 + i % 2, 600, 100 - i) for i in range(5)]
    rows += [(5, 1, 900, 50), (5, 6, 500, 90), (6, 5, 600, 80), (7, 6, 600, 40)]
    rows += [(8, 7, 500, 45), (8, 2, 800, 30), (9, 6, 600, 20), (10, 7, 600, 10)]
    rows += [(11, 6, 600, 5), (12, 7, 600, 1), (13, 6, 600, 0)]
    players = pd.DataFrame(rows, columns=["player_id", "team_id", "n", "direct_m"])
    players["player"] = "Player " + players["player_id"].astype(str)
    players["team"] = "Club " + players["team_id"].astype(str)
    players["lost"] = 12.34
    for name in ("direct_m", "pass_m", "carry_m", "indirect_15"):
        players[f"{name}_percentile"] = 100.0
    players["pass_m"], players["carry_m"], players["indirect_15"] = 23.0, -0.2, 105.0
    players["release_time"] = None
    table = pd.DataFrame({"position": range(7, 0, -1), "team_id": range(7, 0, -1)})
    display = {"players": [{"player_id": 0, "team_id": 1, "xg_30": 1.84}]}
    return players, table, display


def test_the_second_group_leaves_out_top_clubs_and_players_already_shown():
    first, second = findings.standouts(*club_players())
    assert [r["player"] for r in first["rows"]] == [f"Player {i}" for i in range(5)]
    # 5 and 8 count for the club with more receptions, which is a top five club; 6 is at one too
    assert [r["player"] for r in second["rows"]] == [f"Player {i}" for i in (7, 9, 10, 11, 12)]


def test_the_table_shows_values_per_reception():
    first = findings.standouts(*club_players())[0]["rows"]
    # own, by pass, by carry, teammates, xG, losses, release
    values = [value for value, _ in first[0]["cells"]]
    assert values == ["10.0", "2.3", "0.0", "10.5", "1.8", "12.3", "-"]
    assert [rank for _, rank in first[0]["cells"][:4]] == [99] * 4  # 100 is shown as 99
    assert first[0]["cells"][6] == ("-", None)  # no release time, so no percentile
    assert first[1]["cells"][4] == ("-", None)  # no xG for this player


def test_a_higher_percentile_means_fewer_losses_and_a_quicker_pass():
    players, table, display = club_players()
    players["lost"] = range(len(players))  # the first player loses the fewest
    players["release_time"] = [1.0 + i / 100 for i in range(len(players))]  # and is the quickest
    display["players"].append({"player_id": 1, "team_id": 2, "xg_30": 0.5})
    first, second = findings.standouts(players, table, display)[0]["rows"][:2]
    count = len(players)
    best, next_best = (round(100 * (count - i) / count) for i in (1, 2))
    for column in (5, 6):  # losses, release
        assert (first["cells"][column][1], second["cells"][column][1]) == (best, next_best)
    assert (first["cells"][4][1], second["cells"][4][1]) == (50, 0)  # xG: higher value, higher


def test_the_table_has_percentiles_under_players_only_and_the_agreed_words():
    html = findings.render(*results())
    table = html[html.index('<table class="players">') : html.index("</table>")]
    assert re.findall(r"<th>(.*?)</th>", table) == [
        "Player", "Own metres", "By pass", "By carry", "Teammates&#8217; metres",
        "xG, 30 s, per 100&nbsp;attacks", "Losses per&nbsp;100", "Release, s",
    ]  # fmt: skip
    average = table[table.index('<tr class="average">') :]
    assert "<small>" not in average[: average.index("</tr>")]
    assert "<td>Player 7<small>Reds</small></td>" in table
    text = " ".join(Page(html).paragraphs)
    assert (
        "Metres are per reception. Small grey numbers are percentiles: 90 means higher than 90 "
        "out of 100 midfielders compared. For losses and release time, higher means fewer losses "
        "and a quicker pass. The lower group skips top-five clubs."
    ) in text
    assert (
        "All columns except xG are adjusted for position and team style. xG counts attacks "
        "without a loss. Teammates\u2019 metres and xG depend on the whole team and do not repeat, "
        "so do not use them to compare players."
    ) in text


def test_figures_and_chart_are_per_reception_with_one_decimal():
    made_up = results()
    made_up[0]["q3"]["table"][0]["xg_30"]["value"] = 1.25
    html = findings.render(*made_up)
    assert html.count("<b>4.0 m</b>") == 3
    assert "<b>2.3 <small>vs.</small> 1.2</b>" in html
    assert len(re.findall(r"<rect class=\"(?:short|long)\"", html)) == 10
    assert "<b>9.7</b>" in html  # 97 metres per 10 receptions in the result file
    assert html.count("per 10 receptions") == 1  # only the label of the CSV link


def test_links_work_from_github_pages():
    html = findings.render(*results())
    assert 'href="key-findings.pdf">Download PDF' in html
    assert f'href="{findings.REPO_URL}results/made-up_players.csv"' in html
    assert f'href="{findings.METHOD_URL}"' in html


def test_without_a_browser_the_page_is_still_written(monkeypatch, tmp_path):
    monkeypatch.setattr(findings, "PAGE_FILE", tmp_path / "index.html")
    monkeypatch.setattr(findings, "find_browser", lambda: None)
    message = findings.build()
    assert "PDF skipped: no Edge or Chrome found" in message and "\n" not in message
    assert (tmp_path / "index.html").exists()
    assert not (tmp_path / findings.PDF_NAME).exists()


@pytest.mark.skipif(
    "CI" in os.environ or findings.find_browser() is None, reason="needs a local Edge or Chrome"
)
def test_the_pdf_has_at_most_two_pages(tmp_path):
    pdf = tmp_path / findings.PDF_NAME
    assert findings.write_pdf(findings.PAGE_FILE, pdf) is None
    assert 1 <= len(re.findall(rb"/Type\s*/Page\b", pdf.read_bytes())) <= 2


def test_the_committed_page_follows_the_rules():
    check_language(findings.PAGE_FILE.read_text(encoding="utf-8"))
