"""Line charts drawn as plain SVG on the server: no chart library, no CDN, no inline script or style.

Colours come from the --series-N tokens (tokens.css); the template only places shapes with classes.
Following the data-viz rules: one y axis, thin 2px lines, 8px markers, a legend and direct end
labels for up to four series, a hover title on every point, and a table of the same numbers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

WIDTH, HEIGHT = 640, 240
PAD_L, PAD_R, PAD_T, PAD_B = 44, 120, 14, 28  # right padding holds the direct labels


@dataclass
class Series:
    name: str
    slot: int  # 1-4, the fixed categorical order in tokens.css
    values: list[float | None]


@dataclass
class Chart:
    title: str
    labels: list[str]
    series: list[Series]
    percent: bool = False
    width: int = WIDTH
    height: int = HEIGHT
    ticks: list[dict] = field(default_factory=list)
    xs: list[dict] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    end_labels: list[dict] = field(default_factory=list)
    empty: bool = False


def _nice_max(v: float) -> float:
    """The top of a four-step axis whose steps are 1, 2 or 5 times a power of ten (whole counts)."""
    if v <= 0:
        return 4.0
    raw = v / 4
    mag = 10 ** math.floor(math.log10(raw)) if raw >= 1 else 1
    for step in (1, 2, 5, 10):
        if raw <= step * mag:
            return 4 * step * mag
    return 40 * mag


def fmt(v: float | None, percent: bool) -> str:
    if v is None:
        return "No data"
    return f"{v * 100:.0f}%" if percent else f"{v:,.0f}"


def line_chart(title: str, labels: list[str], series: list[Series], percent: bool = False) -> Chart:
    c = Chart(title, labels, series, percent)
    values = [v for s in series for v in s.values if v is not None]
    if not values or len(labels) < 2:
        c.empty = True
        return c
    top = 1.0 if percent else _nice_max(max(values))
    plot_w = c.width - PAD_L - PAD_R
    plot_h = c.height - PAD_T - PAD_B

    def x(i: int) -> float:
        return round(PAD_L + plot_w * i / (len(labels) - 1), 1)

    def y(v: float) -> float:
        return round(PAD_T + plot_h * (1 - v / top), 1)

    c.ticks = [
        {
            "y": y(top * k / 4),
            "label": fmt(top * k / 4, percent),
            "x1": PAD_L,
            "x2": c.width - PAD_R,
        }
        for k in range(5)
    ]
    every = max(1, math.ceil(len(labels) / 6))  # about six date labels, never crowded
    c.xs = [
        {"x": x(i), "label": lab, "show": i % every == 0 or i == len(labels) - 1}
        for i, lab in enumerate(labels)
    ]
    ends = []
    for s in series:
        segs, cur, points = [], [], []
        for i, v in enumerate(s.values):
            if v is None:
                if cur:
                    segs.append(cur)
                cur = []
                continue
            cur.append((x(i), y(v)))
            points.append(
                {
                    "index": i,
                    "x": x(i),
                    "y": y(v),
                    "title": f"{labels[i]}: {s.name} {fmt(v, percent)}",
                }
            )
        if cur:
            segs.append(cur)
        paths = ["M" + " L".join(f"{px},{py}" for px, py in seg) for seg in segs if len(seg) >= 1]
        c.lines.append({"slot": s.slot, "name": s.name, "paths": paths, "points": points})
        last = next((i for i in range(len(s.values) - 1, -1, -1) if s.values[i] is not None), None)
        if last is not None:
            ends.append(
                {
                    "slot": s.slot,
                    "x": c.width - PAD_R + 8,
                    "y": y(s.values[last]),
                    "text": f"{s.name} {fmt(s.values[last], percent)}",
                }
            )
    ends.sort(key=lambda e: e["y"])  # nudge end labels apart so they never overlap
    for i in range(1, len(ends)):
        ends[i]["y"] = max(ends[i]["y"], ends[i - 1]["y"] + 15)
    for e in ends:
        e["y"] = min(e["y"], c.height - PAD_B)
    c.end_labels = ends
    return c
