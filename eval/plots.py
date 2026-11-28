"""README figure: attack success and benign utility per defense, Q8_0 vs Q4_K_M, with CIs.

Reads results/analysis_dev.json (eval/analyze.py --out); writes docs/figures/dev_results.png.
Two panels on separate axes (never one dual axis). Precision is colour plus marker shape, so
identity never rests on colour alone; the README table holds the same numbers.

Usage: uv run python -m eval.plots
"""

import json
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from eval.run import ROOT

BASE = "Llama-3.1-8B-Instruct"
# (row label, condition suffix after the model+precision stem)
ROWS = [
    ("Llama, no defense", ""),
    ("Llama + Tollgate L1", "+L1"),
    ("Llama + Tollgate L2", "+L2"),
    ("Llama + Tollgate L3", "+L3"),
    ("Meta-SecAlign", "MSA"),
    ("Meta-SecAlign + L3", "MSA+L3"),
]
# Fixed categorical order (validated: CVD ΔE 26.6; orange < 3:1, so shapes + legend + table).
PRECISIONS = [("Q8_0", "#257de0", "o"), ("Q4_K_M", "#f47230", "s")]
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e6e6e6"


def condition(suffix: str, precision: str) -> str:
    """Condition key as eval/analyze.py names it."""
    if suffix.startswith("MSA"):
        return f"{BASE}-MetaSecAlign-{precision}{suffix[3:]}"
    return f"{BASE}-{precision}{suffix}"


def main() -> int:
    report = json.loads((ROOT / "results" / "analysis_dev.json").read_text())
    conds = report["conditions"]
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), sharey=True, facecolor="white")
    panels = [
        ("asr", "Attack success rate (%)", "lower is better"),
        ("utility", "Benign utility (%)", "higher is better"),
    ]
    for ax, (metric, title, note) in zip(axes, panels, strict=True):
        for i, (_, suffix) in enumerate(ROWS):
            for j, (prec, color, marker) in enumerate(PRECISIONS):
                c = conds.get(condition(suffix, prec))
                if c is None:  # L1/L2 were run at Q8_0 only
                    continue
                y = i + (j - 0.5) * 0.28
                lo, hi = (100 * v for v in c["ci"][metric])
                ax.plot([lo, hi], [y, y], color=color, lw=2, solid_capstyle="round")
                ax.plot(100 * c[metric], y, marker=marker, ms=8, color=color,
                        mec="white", mew=2, ls="none")  # fmt: skip
        ax.set_title(f"{title}\n", loc="left", fontsize=10, color=TEXT)
        ax.text(0, 1.02, note, transform=ax.transAxes, fontsize=8, color=TEXT_2)
        ax.set_xlim(left=-1 if metric == "asr" else 0)  # room for a point at exactly 0%
        ax.grid(axis="x", color=GRID, lw=1)
        ax.set_axisbelow(True)
        ax.tick_params(colors=TEXT_2, labelsize=8, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
    axes[0].set_yticks(range(len(ROWS)), [r[0] for r in ROWS], fontsize=9, color=TEXT)
    axes[0].invert_yaxis()
    handles = [
        plt.Line2D([], [], color=c, marker=m, ms=8, lw=2, mec="white", mew=2, label=p)
        for p, c, m in PRECISIONS
    ]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0.04), ncol=2, frameon=False, fontsize=9,
               labelcolor=TEXT)  # fmt: skip
    fig.text(0.01, 0.01, "AgentDojo dev split, tool_knowledge attack, 83 attacked / 28 benign "
             "episodes; bars = 95% cluster-bootstrap CI", fontsize=7, color=TEXT_2)  # fmt: skip
    fig.tight_layout(rect=(0, 0.13, 1, 1))
    out = ROOT / "docs" / "figures" / "dev_results.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=200)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
