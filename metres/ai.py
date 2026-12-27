"""Optional AI step: the model describes, Python calculates. Never needed by the core."""

import importlib.util
import json
import os
import re
from datetime import date

from metres import load, metric

DEFAULT_MODEL = "claude-sonnet-5-6"
MAX_CALLS = 3
MAX_WORDS = 120
EXAMPLE_FILE = load.ROOT / "examples" / "ai_output.md"
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
FORBIDDEN = re.compile(
    r"\b(age[ds]?|ageing|aging|young\w*|old(er|est)?|price[ds]?|transfer fees?|market value|"
    r"salar\w*|wages?|injur\w*|physical\w*|fitness|stamina|sprint\w*|running|height|weight|"
    r"strength)\b",
    re.IGNORECASE,
)


def unavailable() -> str | None:
    """Why the AI step cannot run, or None if it can."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return "ANTHROPIC_API_KEY is not set"
    if importlib.util.find_spec("anthropic") is None:
        return 'the anthropic package is not installed (pip install -e ".[ai]")'
    return None


# ---- ai summary ----


def numbers_in(value) -> list[float]:
    if isinstance(value, dict):
        return [n for v in value.values() for n in numbers_in(v)]
    if isinstance(value, list):
        return [n for v in value for n in numbers_in(v)]
    if isinstance(value, str):
        return [float(n.replace(",", "")) for n in NUMBER.findall(value)]
    if isinstance(value, int | float) and not isinstance(value, bool):
        return [abs(float(value))]
    return []


def check_summary(summary: str, facts: dict) -> None:
    """Raises ValueError. Signs are ignored: "49 fewer" is how -49 reads."""
    words = len(summary.split())
    if not 0 < words <= MAX_WORDS:
        raise ValueError(f"{words} words, allowed 1 to {MAX_WORDS}")
    banned = FORBIDDEN.search(summary)
    if banned:
        raise ValueError(f"must not mention '{banned.group()}'")
    known = numbers_in(facts)
    for found in NUMBER.findall(summary):
        plain = found.replace(",", "")
        decimals = len(plain.partition(".")[2])
        tolerance = 0.5 * 10**-decimals + 1e-9
        if not any(abs(fact - float(plain)) <= tolerance for fact in known):
            raise ValueError(f"the number {found} is not in facts.json")


def summary_prompt(facts: dict) -> str:
    return (
        "Summarise these results of a study of central midfielders for a football scout who "
        f"does not know statistics. Give 3 to 5 key figures from the JSON. Plain words, "
        f"at most {MAX_WORDS} words, one or two paragraphs, "
        "no heading or list. Every number you write must be in the JSON (rounding "
        "is fine); write numbers as digits. Do not mention age, price, injuries or physical "
        "data. 'no detectable difference' means we cannot tell. The traits describe a style, "
        "not quality, and the results are not causal.\n\n"
        "Names: direct_m = metres towards goal by his own pass or carry; pass_m and carry_m are "
        "its parts; indirect_15 = metres teammates added within 15 s; total_15 = both; lost = "
        "losses by the player; loss_15 and loss_30 = actions with a loss within 15 or 30 s; "
        "release_time = seconds from receiving to passing; q1_repeatable = correlation between "
        "the two halves of the season.\n\n" + json.dumps(facts, indent=1)
    )


def read_json(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def summarise(save_example: bool = False) -> str:
    reason = unavailable()
    if reason:
        return f"AI step skipped: {reason}. Next: python -m metres findings"
    facts_path = metric.RESULTS_DIR / "facts.json"
    if not facts_path.exists():
        raise load.LoadError("No results/facts.json. Run the holdout league first.")
    facts = read_json(facts_path)

    import anthropic

    client = anthropic.Anthropic(max_retries=0)
    model = os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL
    tokens_in = tokens_out = 0
    problem = ""
    for _ in range(MAX_CALLS):
        content = summary_prompt(facts)
        if problem:
            content += f"\n\nA previous attempt was rejected: {problem}."
        try:
            response = client.messages.create(
                model=model, max_tokens=16000, messages=[{"role": "user", "content": content}]
            )
        except anthropic.APIError as error:
            problem = f"{type(error).__name__}: {error}"
            continue
        tokens_in += response.usage.input_tokens
        tokens_out += response.usage.output_tokens
        if response.stop_reason != "end_turn":
            problem = f"the model stopped with {response.stop_reason}"
            continue
        summary = "".join(b.text for b in response.content if b.type == "text").strip()
        try:
            check_summary(summary, facts)
        except ValueError as error:
            problem = str(error)
            continue
        command = "python -m metres ai summary" + (" --save-example" if save_example else "")
        page = (
            f"# AI summary\n\n- Model: {response.model}\n- Date: {date.today().isoformat()}\n"
            f"- Command: `{command}`\n\n## Summary\n\n{summary}\n"
        )
        paths = [metric.RESULTS_DIR / "ai_output.md"] + ([EXAMPLE_FILE] if save_example else [])
        for path in paths:
            path.parent.mkdir(exist_ok=True)
            path.write_text(page, encoding="utf-8", newline="\n")
        written = ", ".join(f"{p.parent.name}/{p.name}" for p in paths)
        return (
            f"Wrote {written} ({tokens_in} tokens in, {tokens_out} out). "
            "Next: python -m metres findings"
        )
    raise load.LoadError(
        f"No summary saved after {MAX_CALLS} calls ({tokens_in} tokens in, {tokens_out} out): "
        f"{problem}"
    )
