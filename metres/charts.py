"""The three charts, drawn from the holdout results."""

from pathlib import Path

import pandas as pd
from matplotlib.figure import Figure

BLUE = "#2a78d6"
TINT = "#a9cbf2"  # indirect metres: a lighter step of the same blue
INK = "#1f1f1e"
MUTED = "#5f5e58"
GRID = "#e4e3de"
TRAIT_PANELS = [
    ("direct_m", "Direct metres per 10 receptions"),
    ("lost", "Losses per 100 receptions"),
    ("release_time", "Release time, seconds"),
    ("xg_15", "xG after 15 s per 100 kept"),
    ("xg_30", "xG after 30 s per 100 kept"),
]


def style(ax, title: str | None = None) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(GRID)
    ax.tick_params(colors=MUTED, length=0, labelsize=11)
    ax.set_axisbelow(True)
    if title:
        ax.set_title(title, color=INK, fontsize=12, loc="left")


def save(figure: Figure, path: Path) -> None:
    figure.savefig(path, dpi=160, facecolor="white", metadata={"Software": None})


def time_and_metres(summary: dict, path: Path) -> None:
    """(a) own and teammates' metres after 15 s per release time, losses under each bar."""
    bins = summary["q2"]["bins"]
    # the results hold metres per 10 receptions; the chart shows them per reception
    direct = [b["direct_m"]["value"] / 10 for b in bins]
    indirect = [b["indirect_15"]["value"] / 10 for b in bins]
    # parts of opposite sign start at zero instead of covering each other
    base = [d if d * i > 0 else 0 for d, i in zip(direct, indirect, strict=True)]

    figure = Figure(figsize=(8, 5), layout="constrained")
    ax = figure.subplots()
    x = range(len(bins))
    edge = {"edgecolor": "white", "linewidth": 1.5, "width": 0.62}
    ax.bar(x, direct, color=BLUE, label="Own metres", **edge)
    ax.bar(x, indirect, bottom=base, color=TINT, label="Teammates' metres", **edge)
    ax.axhline(0, color=MUTED, linewidth=0.8)
    top = max(max(d, b + i, 0) for d, b, i in zip(direct, base, indirect, strict=True))
    bottom = min(min(d, i, 0) for d, i in zip(direct, indirect, strict=True))
    for n, b in enumerate(bins):
        for value, low, colour in ((direct[n], 0, "white"), (indirect[n], base[n], INK)):
            if abs(value) > 0.07 * (top - bottom):  # only where the number fits
                ax.text(n, low + value / 2, f"{value:.1f}", ha="center", va="center",
                        color=colour, fontsize=11)  # fmt: skip
        total = b["total_15"]["value"] / 10
        height = max(direct[n], base[n] + indirect[n], 0)
        ax.text(n, height + 0.02 * (top - bottom), f"total {total:.1f}", ha="center",
                va="bottom", color=INK, fontsize=11, fontweight="bold")  # fmt: skip
    ax.set_ylim(bottom * 1.1, top * 1.12)
    ax.set_xticks(list(x), [f"{b['bin']}\n{b['lost']['value']:.0f} lost" for b in bins])
    ax.set_xlabel(
        "Release time (below each bar: losses per 100 receptions)", color=MUTED, fontsize=11
    )
    ax.set_ylabel("Metres per reception with a pass, after 15 s", color=MUTED, fontsize=11)
    ax.yaxis.grid(True, color=GRID)
    style(ax)
    figure.legend(loc="outside upper left", ncols=2, frameon=False, fontsize=11)
    save(figure, path)


def players_scatter(players: pd.DataFrame, path: Path) -> None:
    """(b) metres by pass against metres by carry; only the top 3 of each axis are named."""
    figure = Figure(figsize=(8, 6), layout="constrained")
    ax = figure.subplots()
    x, y = players["pass_m"], players["carry_m"]
    ax.scatter(x, y, s=55, color=BLUE, edgecolor="white", linewidth=1.5)
    named = players.loc[x.nlargest(3).index.union(y.nlargest(3).index)]
    middle = (x.min() + x.max()) / 2
    placed: list[float] = []
    gap = 0.045 * (y.max() - y.min())  # keep labels from sitting on one another
    for row in named.sort_values("carry_m").itertuples():
        height = row.carry_m
        while any(abs(height - other) < gap for other in placed):
            height += gap / 4
        placed.append(height)
        # the side where the name covers fewer dots; on a tie, towards the middle
        span = x.max() - x.min()
        length = 0.015 * span * len(row.player)
        level = (y - height).abs() < gap / 2
        left_hits = (level & (x < row.pass_m) & (x > row.pass_m - length)).sum()
        right_hits = (level & (x > row.pass_m) & (x < row.pass_m + length)).sum()
        right = left_hits < right_hits or (left_hits == right_hits and row.pass_m > middle)
        ax.annotate(row.player, (row.pass_m, row.carry_m), color=INK, fontsize=11,
                    xytext=(row.pass_m + (-1 if right else 1) * 0.015 * span, height),
                    ha="right" if right else "left", va="center")  # fmt: skip
    low, high = x.min(), x.max()
    ax.set_xlim(low - 0.2 * (high - low), high + 0.08 * (high - low))
    ax.margins(y=0.08)
    ax.set_xlabel("Metres by pass per 10 receptions", color=MUTED, fontsize=11)
    ax.set_ylabel("Metres by carry per 10 receptions", color=MUTED, fontsize=11)
    ax.grid(True, color=GRID)
    style(ax)
    save(figure, path)


def quarters(summary: dict, path: Path) -> None:
    """(c) one small panel per Q4 value, each with its own single scale."""
    rows = summary["q4"]
    x = [r["quarter"] for r in rows]
    figure = Figure(figsize=(9, 5.5), layout="constrained")
    axes = figure.subplots(2, 3).flat
    for ax, (name, title) in zip(axes, TRAIT_PANELS, strict=False):
        value = [r[name]["value"] for r in rows]
        errors = [
            [v - r[name]["lo"] for v, r in zip(value, rows, strict=True)],
            [r[name]["hi"] - v for v, r in zip(value, rows, strict=True)],
        ]
        errors = [[max(e, 0) for e in side] for side in errors]
        ax.errorbar(x, value, yerr=errors, color=BLUE, marker="o", markersize=6, linewidth=2,
                    elinewidth=1)  # fmt: skip
        ax.set_xticks(x)
        ax.yaxis.grid(True, color=GRID)
        ax.margins(y=0.2)
        style(ax, title)
    axes[5].axis("off")
    axes[5].text(0, 0.6, "15-minute periods 1 to 6.\nStoppage time belongs\nto periods 3 and 6."
                 "\nVertical lines:\n90% intervals.", color=MUTED, fontsize=11,
                 va="center")  # fmt: skip
    save(figure, path)


def draw(summary: dict, players: pd.DataFrame, directory: Path) -> None:
    time_and_metres(summary, directory / "time_and_metres.png")
    players_scatter(players, directory / "players.png")
    quarters(summary, directory / "quarters.png")
