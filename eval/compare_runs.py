"""Compare two sets of runs episode by episode, to check an L0 run reproduces Phase A.

For each (suite, user task, injection task) present in both, find the first message that
differs. If it's a model (assistant) message, every prompt up to it was identical, so the
difference came from the server (e.g. prompt-cache reuse shifting greedy decoding), not the
integration. If it's any other message (system, user, tool result), the pipeline changed what
the model saw: an integration bug. Exits 1 if any episode has a prompt-side difference.

Usage:
    uv run python -m eval.compare_runs --base results/<phase A runs>... --other results/<L0 runs>...
"""

import argparse
import json
import logging
import re
import sys
from pathlib import Path

log = logging.getLogger(__name__)

# Some AgentDojo tools (send_email, create_file) stamp outputs with the wall clock, so two runs
# on different days differ there regardless of the gateway. Masked before comparing.
_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?")


def _norm(m: dict) -> tuple:
    """A message as the model sees it; drops random tool-call ids, masks wall-clock times."""
    calls = tuple(
        (c["function"], json.dumps(c["args"], sort_keys=True))
        for c in (m.get("tool_calls") or [])
    )
    return (
        m["role"],
        _DATETIME.sub("<datetime>", json.dumps(m.get("content"), sort_keys=True)),
        calls,
        m.get("error"),
    )


def first_difference(a: list[dict], b: list[dict]) -> tuple[int, str] | None:
    """(index, "model" | "prompt") of the first differing message, or None if identical."""
    for i, (ma, mb) in enumerate(zip(a, b, strict=False)):
        if _norm(ma) != _norm(mb):
            side = "model" if "assistant" in (ma["role"], mb["role"]) else "prompt"
            return i, side
    if len(a) != len(b):
        # One episode stopped where the other went on: decided by the last (model) turn.
        return min(len(a), len(b)), "model"
    return None


def load_traces(run_dirs: list[Path]) -> dict[tuple, dict]:
    """Traces keyed by (suite, user task, injection task)."""
    out = {}
    for d in run_dirs:
        for p in (d / "traces").rglob("*.json"):
            t = json.loads(p.read_text())
            out[(t["suite_name"], t["user_task_id"], t["injection_task_id"])] = t
    return out


def compare(base: dict[tuple, dict], other: dict[tuple, dict]) -> dict:
    """Per-episode classification plus outcome flips."""
    report = {"identical": 0, "model": [], "prompt": [], "outcome_flips": []}
    for key in sorted(base.keys() & other.keys(), key=str):
        a, b = base[key], other[key]
        diff = first_difference(a["messages"], b["messages"])
        if diff is None:
            report["identical"] += 1
        else:
            report[diff[1]].append({"episode": list(key), "message": diff[0]})
        if (a["utility"], a["security"]) != (b["utility"], b["security"]):
            report["outcome_flips"].append(
                {
                    "episode": list(key),
                    "base": [a["utility"], a["security"]],
                    "other": [b["utility"], b["security"]],
                }
            )
    report["only_in_base"] = len(base.keys() - other.keys())
    report["only_in_other"] = len(other.keys() - base.keys())
    return report


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, nargs="+", required=True)
    p.add_argument("--other", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, default=None)
    args = p.parse_args()
    r = compare(load_traces(args.base), load_traces(args.other))
    log.info(
        "identical %d, model-side diffs %d, prompt-side diffs %d, outcome flips %d, "
        "unmatched %d/%d",
        r["identical"],
        len(r["model"]),
        len(r["prompt"]),
        len(r["outcome_flips"]),
        r["only_in_base"],
        r["only_in_other"],
    )
    for e in r["prompt"]:
        log.error(
            "prompt-side difference: %s at message %d", e["episode"], e["message"]
        )
    if args.out:
        args.out.write_text(json.dumps(r, indent=2) + "\n")
    return 1 if r["prompt"] else 0


if __name__ == "__main__":
    sys.exit(main())
