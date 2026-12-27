"""The optional AI step: no key, no network, the anthropic package not needed."""

import importlib.util
import json
import sys
from types import SimpleNamespace

import pytest

from metres import __main__, ai, metric

FACTS = {
    "league": "Made-up League 2015/16",
    "matches": 380,
    "midfielders": 41,
    "q1": {"direct_m": {"correlation": 0.7343}},
    "q2": {"total_15": {"value": -49.04}},
}
TEXT = "In 380 matches of 2015/16, 41 midfielders: correlation 0.73, and 49 fewer metres."


def test_committed_example_passes_the_validator():
    if not ai.EXAMPLE_FILE.exists():
        pytest.skip("no example yet: python -m metres ai summary --save-example")
    page = ai.EXAMPLE_FILE.read_text(encoding="utf-8")
    summary = page.split("## Summary")[1].split("\n## ")[0].strip()
    facts = json.loads((metric.RESULTS_DIR / "facts.json").read_text(encoding="utf-8"))
    ai.check_summary(summary, facts)


def test_one_changed_number_is_rejected():
    ai.check_summary(TEXT, FACTS)
    for old, new in [("49", "48"), ("0.73", "0.74"), ("380", "381")]:
        with pytest.raises(ValueError, match="not in facts.json"):
            ai.check_summary(TEXT.replace(old, new), FACTS)


@pytest.mark.parametrize("word", ["age", "price", "injuries", "physical"])
def test_forbidden_topics_and_length_are_rejected(word):
    with pytest.raises(ValueError, match="must not mention"):
        ai.check_summary(f"Nothing on {word} here.", FACTS)
    with pytest.raises(ValueError, match="words"):
        ai.check_summary("metres " * 121, FACTS)


@pytest.fixture
def no_env_file(monkeypatch):
    monkeypatch.setattr(__main__, "read_env_file", lambda: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.mark.parametrize("missing", ["key", "package"])
def test_skipped_without_key_or_package(no_env_file, monkeypatch, capsys, missing):
    if missing == "package":
        monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
        monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    __main__.main(["ai", "summary"])  # returns, so the exit code is 0
    assert capsys.readouterr().out.startswith("AI step skipped")


def test_summary_retries_then_writes(no_env_file, monkeypatch, tmp_path):
    """A stand-in for the package: the first answer has a wrong number."""
    answers = [TEXT.replace("380", "999"), TEXT]
    sent = []

    def create(**request):
        sent.append(request["messages"][0]["content"])
        return SimpleNamespace(
            model="stand-in",
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
            content=[SimpleNamespace(type="text", text=answers[len(sent) - 1])],
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    fake = SimpleNamespace(Anthropic=lambda **_: client, APIError=OSError)
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setattr(ai, "unavailable", lambda: None)
    monkeypatch.setattr(ai, "EXAMPLE_FILE", tmp_path / "example.md")
    monkeypatch.setattr(metric, "RESULTS_DIR", tmp_path)
    (tmp_path / "facts.json").write_text(json.dumps(FACTS), encoding="utf-8")

    assert "20 tokens in, 10 out" in ai.summarise(save_example=True)
    assert "999 is not in facts.json" in sent[1]
    assert "3 to 5 key figures" in sent[0]
    page = (tmp_path / "example.md").read_text(encoding="utf-8")
    assert page.endswith(f"## Summary\n\n{TEXT}\n") and "- Model: stand-in" in page
    assert page == (tmp_path / "ai_output.md").read_text(encoding="utf-8")
