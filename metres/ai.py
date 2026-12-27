"""Optional AI step: the model suggests, Python calculates. Never needed by the core."""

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

# Column names and definitions are all the model gets: no values, names or results.
COLUMNS = {
    "receptions_per_match": "receptions / matches played",
    "pressed_share": "share of receptions under pressure",
    "mean_x": "average reception position, higher = closer to the opponent's goal",
    "wide_share": "share of receptions in the two outer lanes",
    "xg_rate": "mean xG of the team's shots within 30 s, actions in which the ball was kept",
    "indirect_15": "mean metres teammates added after his pass, within 15 s of the reception",
    "direct_m": "metres towards goal by his own pass or carry, adjusted for place and team style",
    "pass_m": "the part of direct_m gained by pass",
    "carry_m": "the part of direct_m gained by carry",
    "lost": "share of receptions he loses the ball, adjusted for place and team style",
    "release_time": "seconds from reception to pass, adjusted for place and team style",
}


def blocked(x: str, y: str) -> bool:
    """Pairs linked by definition or already reported."""
    pair = {x, y}
    return (
        x == y
        or pair <= set(metric.TRAITS)
        or ("indirect_15" in pair and bool(pair & {"direct_m", "pass_m"}))
        or ("mean_x" in pair and bool(pair & {"xg_rate", "indirect_15"}))
    )


def validate(hypotheses: list[dict]) -> list[dict]:
    if len(hypotheses) != 3:
        raise ValueError(f"expected 3 hypotheses, got {len(hypotheses)}")
    for h in hypotheses:
        if h["x"] not in COLUMNS or h["y"] not in COLUMNS:
            raise ValueError(f"unknown column in {h['x']} / {h['y']}")
        if blocked(h["x"], h["y"]):
            raise ValueError(f"blocked pair {h['x']} / {h['y']}")
        if h["direction"] not in ("+", "-"):
            raise ValueError(f"direction must be + or -, got {h['direction']}")
    if len({frozenset((h["x"], h["y"])) for h in hypotheses}) != 3:
        raise ValueError("the same pair twice")
    return hypotheses


def unavailable() -> str | None:
    """Why the AI step cannot run, or None if it can."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return "ANTHROPIC_API_KEY is not set"
    if importlib.util.find_spec("anthropic") is None:
        return 'the anthropic package is not installed (pip install -e ".[ai]")'
    return None


def schema() -> dict:
    column = {"type": "string", "enum": list(COLUMNS)}
    hypothesis = {
        "type": "object",
        "properties": {
            "x": column,
            "y": column,
            "direction": {"type": "string", "enum": ["+", "-"]},
            "reason": {"type": "string", "description": "one football sentence"},
        },
        "required": ["x", "y", "direction", "reason"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"hypotheses": {"type": "array", "items": hypothesis}},
        "required": ["hypotheses"],
        "additionalProperties": False,
    }


def prompt() -> str:
    columns = "\n".join(f"- {name}: {meaning}" for name, meaning in COLUMNS.items())
    traits = ", ".join(metric.TRAITS)
    return (
        "We study central midfielders in one football league season, one row per player. "
        "Propose exactly 3 hypotheses about a monotonic link between two of these columns. "
        "Each has x, y, a direction (+ or -) and a reason in one football sentence.\n\n"
        f"Columns:\n{columns}\n\n"
        f"Not allowed: two of {traits}; indirect_15 with direct_m or pass_m; "
        "mean_x with xg_rate or indirect_15. Use each pair once."
    )


def propose() -> str:
    reason = unavailable()
    if reason:
        return f"AI step skipped: {reason}. Next: python -m metres run --league <dev league>"
    if metric.method_tagged():
        return (
            f"Nothing proposed: {metric.METHOD_TAG} exists, the hypotheses are frozen. "
            "Next: python -m metres run --league <holdout league>"
        )

    import anthropic

    client = anthropic.Anthropic(max_retries=0)  # so that MAX_CALLS really is the limit
    model = os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL
    tokens_in = tokens_out = 0
    problem = ""
    for _ in range(MAX_CALLS):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=16000,
                output_config={"format": {"type": "json_schema", "schema": schema()}},
                messages=[{"role": "user", "content": prompt()}],
            )
        except anthropic.APIError as error:
            problem = f"{type(error).__name__}: {error}"
            continue
        tokens_in += response.usage.input_tokens
        tokens_out += response.usage.output_tokens
        if response.stop_reason != "end_turn":
            problem = f"the model stopped with {response.stop_reason}"
            continue
        try:
            answer = "".join(b.text for b in response.content if b.type == "text")
            hypotheses = validate(json.loads(answer)["hypotheses"])
        except (ValueError, KeyError) as error:
            problem = str(error)
            continue
        saved = {"model": response.model, "date": date.today().isoformat()}
        metric.HYPOTHESES_FILE.parent.mkdir(exist_ok=True)
        metric.HYPOTHESES_FILE.write_text(
            json.dumps({**saved, "hypotheses": hypotheses}, indent=1) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return (
            f"Saved 3 hypotheses to examples/hypotheses.json ({tokens_in} tokens in, "
            f"{tokens_out} out). Next: python -m metres run --league <dev league>"
        )
    raise load.LoadError(
        f"No hypotheses saved after {MAX_CALLS} calls ({tokens_in} tokens in, {tokens_out} out): "
        f"{problem}"
    )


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
        f"does not know statistics. Plain words, at most {MAX_WORDS} words, one or two "
        "paragraphs, no heading or list. Every number you write must be in the JSON (rounding "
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


def hypothesis_table() -> str:
    """Rendered from the result files, never by the model."""
    leagues = load.read_leagues()
    by_role = {settings.get("role"): key for key, settings in leagues.items()}

    def tested(role):
        path = metric.RESULTS_DIR / f"{by_role[role]}_summary.json"
        return {(h["x"], h["y"]): h for h in read_json(path)["hypotheses"]}

    def outcome(h):
        if h is None:
            return "not tested"
        word = "passed" if h["passed"] else "failed"
        return f"{word} (rho {h['rho']:.2f}, adjusted p {h['p_adjusted']:.2f})"

    dev, holdout = tested("dev"), tested("holdout")
    lines = [
        f"| x | y | Predicted | {leagues[by_role['dev']]['name']} (dev) | "
        f"{leagues[by_role['holdout']]['name']} (holdout) |",
        "|---|---|---|---|---|",
    ]
    for h in read_json(metric.HYPOTHESES_FILE)["hypotheses"]:
        pair = (h["x"], h["y"])
        lines.append(
            f"| {h['x']} | {h['y']} | {h['direction']} | {outcome(dev.get(pair))} | "
            f"{outcome(holdout.get(pair))} |"
        )
    return "\n".join(lines)


def summarise(save_example: bool = False) -> str:
    reason = unavailable()
    if reason:
        return f"AI step skipped: {reason}. Next: python -m metres findings"
    facts_path = metric.RESULTS_DIR / "facts.json"
    if not facts_path.exists():
        raise load.LoadError("No results/facts.json. Run the holdout league first.")
    facts = read_json(facts_path)
    table = hypothesis_table() if metric.HYPOTHESES_FILE.exists() else "None proposed."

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
            f"- Command: `{command}`\n\n## Summary\n\n{summary}\n\n## Hypotheses\n\n{table}\n"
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
