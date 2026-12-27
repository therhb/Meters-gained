"""Optional AI step: the model describes, Python calculates. Never needed by the core."""

import importlib.util
import json
import os
import re
from datetime import date

from metres import load, metric

DEFAULT_MODEL = "claude-sonnet-5-6"
MAX_CALLS = 3
MAX_WORDS = 90
MAX_NUMBERS = 3
LAST_LINE = "For a scout:"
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
    words = sum(word != "-" for word in summary.split())  # a bullet mark is not a word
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


def check_shape(summary: str) -> None:
    """Raises ValueError: a bold sentence, three bullets, "For a scout:", few numbers."""
    lines = summary.splitlines()
    filled = [line.strip() for line in lines if line.strip()]
    if len(filled) != 5:
        raise ValueError(
            f"expected 5 lines (bold sentence, 3 bullets, last line), got {len(filled)}"
        )
    head, *bullets, last = filled
    if not (head.startswith("**") and head.rstrip(".!").endswith("**") and head.count("**") == 2):
        raise ValueError("the first line must be one sentence in bold")
    if not all(line.startswith("- ") for line in bullets):
        raise ValueError('lines 2 to 4 must be bullets starting with "- "')
    if not last.startswith(LAST_LINE):
        raise ValueError(f'the last line must start with "{LAST_LINE}"')
    # without it Markdown pulls the last line into the third bullet
    if lines[-2].strip():
        raise ValueError(f'put a blank line before "{LAST_LINE}"')
    for line in filled:
        text = line.removeprefix("- ").replace("**", "")
        if len(re.split(r"(?<=[.!?])\s+", text)) != 1 or not text.endswith((".", "!", "?")):
            raise ValueError(f"each line must be exactly one sentence: {line}")
    numbers = len(NUMBER.findall(summary))
    if numbers > MAX_NUMBERS:
        raise ValueError(f"{numbers} numbers, allowed {MAX_NUMBERS}")


def summary_prompt(facts: dict) -> str:
    return (
        "Write a summary of a study of central midfielders for a football scout who has 30 "
        "seconds and no statistics background.\n\n"
        "Output exactly this shape and nothing else:\n\n"
        "**One sentence with the main finding: do midfielders repeat their own metres through "
        "the season?**\n\n"
        "- One sentence: what playing faster goes with.\n"
        "- One sentence: whether chances (xG) differed between quick and slow play.\n"
        "- One sentence: what forward actions of over 20 metres bring.\n\n"
        f"{LAST_LINE} one sentence on how to use this.\n\n"
        f"At most {MAX_WORDS} words. At most {MAX_NUMBERS} numbers in the whole text, counting "
        "every one, also in a time, a distance or a season. Write numbers as digits, and only "
        "numbers that are in the JSON (rounding is fine). Plain football English, short active "
        'sentences. Do not write "per 100 actions" or "correlation", and do not add a list of '
        "caveats. Do not claim that one thing causes another: say what goes with what or what "
        "follows what. Do not mention age, price, injuries or physical data.\n\n"
        "Take every verdict from the JSON, and its direction: q1_repeatable.direct_m.verdict "
        "for the first sentence; q2_quick_minus_slow (quick minus slow, so 'lower' means less "
        "when playing faster) for the first two bullets, where total_15 is the ground the team "
        "gained, lost is balls lost by the player and xg_15 and xg_30 are chances; "
        "q3_xg over_20 (against shorter gains) for the third bullet. 'no detectable "
        "difference' means we cannot tell. The traits describe a style, not quality.\n\n"
        + json.dumps(facts, indent=1)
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
            check_shape(summary)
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
