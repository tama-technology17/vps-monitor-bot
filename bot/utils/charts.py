"""Pembuat grafik tren CPU/RAM (PNG) dari riwayat metrik SQLite."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO
from typing import Sequence
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

MAX_POINTS = 400

_COLORS = {"cpu": "#2563eb", "mem": "#16a34a"}


def _downsample(rows: Sequence[dict], max_points: int = MAX_POINTS) -> list[dict]:
    items = list(rows)
    if len(items) <= max_points:
        return items
    step = len(items) / float(max_points)
    picked = [items[int(i * step)] for i in range(max_points)]
    if picked[-1] is not items[-1]:
        picked[-1] = items[-1]
    return picked


def render_history_chart(rows: Sequence[dict], kind: str, title: str, tz: ZoneInfo, hours: float = 24.0) -> bytes:
    """Render grafik garis persentase (0-100) ke bytes PNG. `kind`: 'cpu' atau 'mem'."""
    key = "cpu" if kind == "cpu" else "ram"
    color = _COLORS.get(kind, "#2563eb")
    data = _downsample(rows)
    xs = [datetime.fromtimestamp(float(r["ts"]), tz) for r in data]
    ys = [float(r[key]) for r in data]

    fig = Figure(figsize=(8.2, 4.2), dpi=110)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(111)
    ax.set_facecolor("#f8fafc")
    fig.patch.set_facecolor("white")

    if xs:
        ax.plot(xs, ys, color=color, linewidth=2.0, marker="o" if len(xs) <= 40 else None, markersize=3)
        ax.fill_between(xs, ys, color=color, alpha=0.12)
        locator = mdates.AutoDateLocator(minticks=4, maxticks=8)
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator, tz=tz))
    ax.set_ylim(0, 105)
    ax.set_ylabel("Persen (%)", fontsize=9)
    ax.set_title(title, fontsize=12, fontweight="bold")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.tick_params(labelsize=8)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    fig.tight_layout()
    buffer = BytesIO()
    fig.savefig(buffer, format="png")
    buffer.seek(0)
    return buffer.getvalue()
