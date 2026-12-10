"""Report charts in the agreed house style (style B, decided 10 Dec 2026).

Usage (from the repository root):
    py scripts/make_figures.py --control-dir out/control-sonnet-on --out figures

Writes each figure as SVG (vector, for Word) and PNG at 300 dpi, 16 cm wide.
Businesses are shown as Business A to L (decided 10 Dec 2026), in the order of
data/evaluation-bundles.json.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

# House palette: one colour per stage, shared with the diagrams.
STAGE = {
    "capture": "#2F6DB5",
    "requirements": "#2E7D4F",
    "judge": "#6B45A8",
    "output": "#B8681A",
    "evaluation": "#56657A",
}
VERDICT = {"MET": "#2E7D4F", "PARTIAL": "#B8681A", "NOT_MET": "#B3261E"}
INK, GREY, LIGHT = "#1F2A44", "#8A93A3", "#E2E5EA"
WIDTH_IN = 16 / 2.54

plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
        "font.size": 10,
        "axes.edgecolor": GREY,
        "axes.labelcolor": INK,
        "xtick.color": INK,
        "ytick.color": INK,
        "svg.fonttype": "none",
    }
)

ROWS = ["T1-01", "T1-02", "T1-03", "T1-04", "T1-06", "T1-07"] + [f"T2-{i:02d}" for i in range(1, 17)]
SHORT = {"MET": "M", "PARTIAL": "P", "NOT_MET": "N"}


def business_aliases() -> dict[str, str]:
    bundles = json.loads((ROOT / "data" / "evaluation-bundles.json").read_text(encoding="utf-8"))
    names = [b["flow_id"] for b in bundles["bundles"]]
    return {name: f"Business {chr(65 + i)}" for i, name in enumerate(names)}


def save(fig, out: Path, stem: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / f"{stem}.svg", bbox_inches="tight")
    fig.savefig(out / f"{stem}.png", dpi=300, bbox_inches="tight")
    plt.close(fig)
    print(out / f"{stem}.png")


def fig_4_4_controlled_test(control_dir: Path, out: Path) -> None:
    """22 rows x 2 versions of the test site: SubGuard's verdict, with the answer key where they differ."""
    key = {}
    with (ROOT / "data" / "control-answer-key.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            key[(r["flow_url"].split(":", 1)[1], r["requirement_code"])] = r["label"]
    sites = [("control-compliant", "Compliant version"), ("control-violating", "Violating version")]
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 3.6))
    gap = 0.6
    xs = [i + (gap if i >= 6 else 0) for i in range(len(ROWS))]
    for j, (site, label) in enumerate(sites):
        y = (1 - j) * 1.35
        ax.text(-0.4, y + 0.45, label, ha="right", va="center", fontsize=10, color=INK)
        for x, code in zip(xs, ROWS):
            got = json.loads((control_dir / f"{site}__{code}.json").read_text(encoding="utf-8"))["finding"]["verdict"]
            want = key[(site, code)]
            ax.add_patch(FancyBboxPatch((x + 0.07, y + 0.07), 0.86, 0.76, boxstyle="round,pad=0,rounding_size=0.14",
                                        facecolor=VERDICT[got], edgecolor=INK if got != want else "none",
                                        linewidth=1.8))
            ax.text(x + 0.5, y + 0.43, SHORT[got], ha="center", va="center", fontsize=9, color="white", fontweight="bold")
            if got != want:
                ax.add_patch(plt.Circle((x + 0.88, y + 0.9), 0.32, facecolor="white", edgecolor=INK, linewidth=1.2, zorder=5))
                ax.text(x + 0.88, y + 0.89, SHORT[want], ha="center", va="center", fontsize=8, color=INK, zorder=6, fontweight="bold")
    for x, code in zip(xs, ROWS):
        ax.text(x + 0.5, -0.12, code, ha="center", va="top", rotation=90, fontsize=8.5, color=INK)
    for lo, hi, text in [(0, 5, "Tier 1: CPA 1999, s.17"), (6, 21, "Tier 2: ETT Regulations 2024")]:
        ax.plot([xs[lo] + 0.07, xs[hi] + 0.93], [2.55, 2.55], color=STAGE["requirements"], linewidth=1.6)
        ax.text((xs[lo] + xs[hi] + 1) / 2, 2.7, text, ha="center", va="bottom", fontsize=10,
                color=STAGE["requirements"], fontweight="bold")
    ly = -2.75
    items = [("MET", "M  met"), ("PARTIAL", "P  partial"), ("NOT_MET", "N  not met")]
    lx = xs[0]
    for v, text in items:
        ax.add_patch(FancyBboxPatch((lx, ly), 0.6, 0.5, boxstyle="round,pad=0,rounding_size=0.1", facecolor=VERDICT[v], edgecolor="none"))
        ax.text(lx + 0.85, ly + 0.25, text, va="center", fontsize=9, color=INK)
        lx += 4.4
    lx, ly = xs[0], ly - 0.9
    ax.add_patch(FancyBboxPatch((lx, ly), 0.6, 0.5, boxstyle="round,pad=0,rounding_size=0.1", facecolor=GREY, edgecolor=INK, linewidth=1.8))
    ax.add_patch(plt.Circle((lx + 0.6, ly + 0.5), 0.2, facecolor="white", edgecolor=INK, linewidth=1.2))
    ax.text(lx + 1.05, ly + 0.25, "outlined: SubGuard differs from the answer key (corner letter = key)", va="center", fontsize=9, color=INK)
    ax.set_xlim(-6.4, xs[-1] + 1.2)
    ax.set_ylim(ly - 0.3, 3.3)
    ax.set_aspect("equal")
    ax.axis("off")
    save(fig, out, "fig-4-4-controlled-test")


# Per-business judge cost, screenshots on (USD; estimates scaled to the measured Console total).
# Source: SubGuard FYP2 content pack, Ch4 part 2, 10 Dec 2026. CHi is added once its Console cost is read.
COST_USD = {
    "smi": 0.21, "fitnessfirst": 0.59, "coway": 0.94, "pandai": 0.11, "astro": 0.72,
    "unifi": 0.25, "sooka": 0.07, "illy": 0.42, "netflix": 0.16, "spotify": 0.22,
}


def fig_4_8_cost(out: Path) -> None:
    alias = business_aliases()
    rows = sorted(COST_USD.items(), key=lambda kv: kv[1])
    labels = [alias.get(k, k) for k, _ in rows]
    values = [v for _, v in rows]
    avg = sum(values) / len(values)
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 3.4))
    colors = [STAGE["judge"] if v == max(values) else "#B9A7D9" for v in values]
    bars = ax.barh(labels, values, color=colors, height=0.62)
    for b, v in zip(bars, values):
        ax.text(v + 0.012, b.get_y() + b.get_height() / 2, f"{v:.2f}", va="center", fontsize=9, color=INK)
    ax.axvline(avg, color=GREY, linestyle=(0, (4, 3)), linewidth=1)
    ax.text(avg + 0.01, len(values) - 0.35, f"average {avg:.2f}", fontsize=9, color=GREY, va="bottom")
    ax.set_xlabel("Judge cost per business (USD, screenshots on)")
    ax.set_xlim(0, max(values) * 1.18)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", color=LIGHT, linewidth=0.8)
    ax.set_axisbelow(True)
    save(fig, out, "fig-4-8-cost-per-business")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--control-dir", default="out/control-sonnet-on")
    parser.add_argument("--out", default="figures")
    args = parser.parse_args(argv)
    out = Path(args.out)
    fig_4_4_controlled_test(Path(args.control_dir), out)
    fig_4_8_cost(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
