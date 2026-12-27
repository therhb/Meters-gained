"""The findings page on made-up results: language rules, word limit and every verdict variant."""

import re
from html.parser import HTMLParser
from itertools import product

import pandas as pd
import pytest

from metres import findings, metric

MAX_WORDS = 300
MAX_NUMBERS = 4
NOT_ALLOWED = re.compile(
    r"\b(coefficients?|residuals?|regressions?|intervals?|significan\w*|samples?|holdout|"
    r"datasets?|metrics?|edges?|p-values?)\b",
    re.IGNORECASE,
)
EXPLAINED = {
    "correlation": "1 means the two halves match perfectly, 0 means no link at all",
    "percentile": "90 means higher than 90 out of 100 midfielders compared",
    "xG": "the chance that a shot becomes a goal",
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


def results(speed="lower", repeat="repeatable", q3=("higher",) * 4, disagree=False):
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
        "q2": {"quick_minus_slow": {"total_15": {"verdict": speed}}, "bins": bins},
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
        },
    }
    players = pd.DataFrame(
        {
            "player": [f"Player {i}" for i in range(8)],
            "team": "Reds",
            "direct_m": range(8),
            "pass_m_percentile": [0, 10, 20, 30, 40, 50, 60, 100],
            "carry_m_percentile": [5] * 8,
            "lost": range(8),
            "release_time": [1.25] * 7 + [None],
        }
    )
    return summary, players


def check_language(html: str) -> None:
    page = Page(html)
    text = " ".join(page.paragraphs)
    assert len(text.split()) <= MAX_WORDS, f"{len(text.split())} words"

    banned = NOT_ALLOWED.search(" ".join(page.everything))
    assert not banned, f"not allowed: {banned.group()}"
    for paragraph in page.paragraphs:
        assert len(re.findall(r"\d+(?:[./]\d+)?", paragraph)) <= MAX_NUMBERS, paragraph

    sentences = [s for p in page.paragraphs for s in re.split(r"(?<=[.!?])\s+", p)]
    for word, explanation in EXPLAINED.items():
        using = [s for s in sentences if re.search(rf"\b{word}\b", s, re.IGNORECASE)]
        if using:
            assert explanation in using[0], f"{word} is not explained at first use: {using[0]}"


@pytest.mark.parametrize("speed, repeat, disagree", product(VERDICTS, REPEAT, [False, True]))
def test_speed_and_repeat_variants_render_within_the_rules(speed, repeat, disagree):
    html = findings.render(*results(speed, repeat, disagree=disagree))
    check_language(html)
    assert findings.ANSWER_SPEED[speed] in Page(html).paragraphs[2]
    assert ("Who stands out" in html) == (repeat != "not repeatable")
    assert ("should not be used to choose players" in html) == (repeat == "not repeatable")
    assert ("Take care" in html) == disagree


@pytest.mark.parametrize("q3", product(VERDICTS, repeat=4))
def test_every_chances_variant_renders_within_the_rules(q3):
    for disagree in (False, True):
        check_language(findings.render(*results(q3=q3, disagree=disagree)))


def test_sections_come_in_order_and_the_page_is_self_contained():
    html = findings.render(*results())
    headings = re.findall(r"<h[12]>(.*?)</h[12]>", html)
    assert headings[1:] == [
        "What we counted",
        "Does it matter how fast they play?",
        "Do players repeat it?",
        "Who stands out",
        "Do metres bring chances?",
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


def test_percentiles_stop_at_99_and_losses_are_reversed():
    rows = findings.standouts(results()[1])
    assert rows[0]["player"] == "Player 7" and rows[0]["percentiles"][0] == 99
    assert rows[0]["percentiles"][2] == 0  # most losses
    assert rows[0]["release"] == "-"


def test_the_committed_page_follows_the_rules():
    check_language(findings.PAGE_FILE.read_text(encoding="utf-8"))
