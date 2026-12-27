"""Optional AI step: the model suggests, Python calculates. Never needed by the core."""

import importlib.util
import json
import os
from datetime import date

from metres import load, metric

DEFAULT_MODEL = "claude-sonnet-5-6"
MAX_CALLS = 3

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
