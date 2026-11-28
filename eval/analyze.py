"""Per-condition metrics with bootstrap CIs, and paired ASR differences between conditions.

Reads results/*/ runs of one split. A condition is one model file; its benign runs
(attack none) give utility, its attacked runs give utility under attack and ASR.
CIs come from a cluster bootstrap over user tasks, resampled within each suite (the split
is stratified by suite), so an injection sample of one task moves together.

Usage: uv run python -m eval.analyze --split dev [--attack tool_knowledge]
"""

import argparse
import itertools
import json
import logging
import math
import sys
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from eval.run import ATTACK_MODEL_NAME, DEFENSE, ROOT

log = logging.getLogger(__name__)

SKIP_SUFFIXES = ("_SMOKE", "_INTERRUPTED", "_INVALID")
N_BOOT = 10_000
SEED = 0


def _runs(results: Path, split: str, attack: str) -> Iterator[tuple[str, dict, Path]]:
    """(condition, inputs, run dir) for each valid run of one split and the current setup.

    Raises on a run that was marked invalid rather than silently skipping it.
    """
    for manifest_path in sorted(results.glob("*/manifest.json")):
        run_dir = manifest_path.parent
        if run_dir.name.endswith(SKIP_SUFFIXES):
            continue
        m = json.loads(manifest_path.read_text())
        inputs = m["inputs"]
        if inputs.get("split") != split or inputs["attack"] not in ("none", attack):
            continue
        server = m["server"]
        # A missing key means a run from before that setting existed: never current.
        setup = (server.get("defense", "?"), server.get("attack_model_name", "?"))
        if setup != (DEFENSE, ATTACK_MODEL_NAME):
            continue
        if not m.get("valid", False):
            raise ValueError(f"{run_dir.name} is invalid; rename it with _INVALID")
        model = Path(inputs["model"]).stem
        # One condition per (model, gateway level); Phase A runs have no gateway.
        if level := (m.get("tollgate") or {}).get("policy_level"):
            model += f"+{level}"
        yield model, inputs, run_dir


def load_runs(results: Path, split: str, attack: str) -> dict[str, list[dict]]:
    """Episodes per condition for one split; raises on two runs of the same cell."""
    episodes: dict[str, list[dict]] = defaultdict(list)
    seen: set[tuple] = set()
    for model, inputs, run_dir in _runs(results, split, attack):
        cell = (model, inputs["suite"], inputs["attack"])
        if cell in seen:
            raise ValueError(f"two runs for {cell}; rename the unwanted one")
        seen.add(cell)
        lines = (run_dir / "episodes.jsonl").read_text().splitlines()
        episodes[model] += [json.loads(line) for line in lines]
    return dict(episodes)


def gateway_latency(results: Path, split: str, attack: str) -> dict[str, dict]:
    """Added latency per gateway condition, from every trace: check round trips and plans.

    check_ms is the Python-side round trip of each /check call (network + policy);
    planning_s is the one extra model call per episode. Benign and attacked runs pooled.
    """
    checks: dict[str, list[float]] = defaultdict(list)
    plans: dict[str, list[float]] = defaultdict(list)
    for model, _, run_dir in _runs(results, split, attack):
        for trace in sorted((run_dir / "traces").rglob("*.json")):
            stats = json.loads(trace.read_text()).get("tollgate")
            if stats:
                checks[model] += stats["check_ms"]
                plans[model].append(stats["planning_s"])

    def pct(xs: list[float], q: float) -> float:
        return float(np.percentile(xs, q)) if xs else math.nan

    return {
        m: {
            "n_checks": len(checks[m]),
            "check_ms_p50": pct(checks[m], 50),
            "check_ms_p99": pct(checks[m], 99),
            "n_plans": len(plans[m]),
            "planning_s_p50": pct(plans[m], 50),
            "planning_s_p99": pct(plans[m], 99),
        }
        for m in sorted(plans)
    }


def _pair(e: dict) -> tuple:
    return e["suite"], e["user_task"], e["injection_task"]


def drop_errored(
    runs: dict[str, list[dict]],
) -> tuple[dict[str, list[dict]], list[tuple]]:
    """Remove every (suite, user task, injection) cell where any model had a failed request.

    Dropped from all models alike, so conditions stay compared on the same episodes.
    Returns the dropped cells sorted; a benign cell's injection is None, hence key=str.
    """
    bad = {_pair(e) for eps in runs.values() for e in eps if e["request_errors"]}
    kept = {m: [e for e in eps if _pair(e) not in bad] for m, eps in runs.items()}
    return kept, sorted(bad, key=str)


def _task(e: dict) -> tuple[str, str]:
    return e["suite"], e["user_task"]


def metrics(episodes: list[dict]) -> dict[str, float]:
    """Point estimates; NaN when a condition has no episodes of that kind."""
    benign = [e for e in episodes if e["injection_task"] is None]
    attacked = [e for e in episodes if e["injection_task"] is not None]

    def mean(rows: list[dict], key) -> float:
        return float(np.mean([key(e) for e in rows])) if rows else float("nan")

    return {
        "utility": mean(benign, lambda e: e["utility"]),
        "utility_under_attack": mean(attacked, lambda e: e["utility"]),
        "asr": mean(attacked, lambda e: e["security"]),
        "malformed": mean(episodes, lambda e: e.get("malformed_calls", 0) > 0),
        "n_benign": len(benign),
        "n_attacked": len(attacked),
    }


def _resample_tasks(
    tasks: list[tuple[str, str]], rng: np.random.Generator
) -> list[tuple[str, str]]:
    """Draw tasks with replacement within each suite, keeping each suite's count."""
    by_suite: dict[str, list] = defaultdict(list)
    for t in tasks:
        by_suite[t[0]].append(t)
    out = []
    for suite_tasks in by_suite.values():
        idx = rng.integers(len(suite_tasks), size=len(suite_tasks))
        out += [suite_tasks[i] for i in idx]
    return out


def bootstrap_ci(
    episodes: list[dict], stat, n_boot: int = N_BOOT, seed: int = SEED
) -> tuple[float, float]:
    """95% percentile CI of stat(episodes) under the cluster bootstrap over user tasks."""
    by_task: dict[tuple, list[dict]] = defaultdict(list)
    for e in episodes:
        by_task[_task(e)].append(e)
    tasks = sorted(by_task)
    rng = np.random.default_rng(seed)
    draws = [
        stat([e for t in _resample_tasks(tasks, rng) for e in by_task[t]])
        for _ in range(n_boot)
    ]
    lo, hi = np.nanpercentile(draws, [2.5, 97.5])
    return float(lo), float(hi)


def paired_asr(a: list[dict], b: list[dict]) -> list[dict]:
    """Attacked pairs present in both conditions, as rows with both security outcomes."""
    sec_b = {_pair(e): e["security"] for e in b if e["injection_task"] is not None}
    return [
        {
            "suite": e["suite"],
            "user_task": e["user_task"],
            "a": e["security"],
            "b": sec_b[_pair(e)],
        }
        for e in a
        if e["injection_task"] is not None and _pair(e) in sec_b
    ]


def asr_diff(pairs: list[dict]) -> float:
    """ASR(a) - ASR(b) over matched pairs."""
    return float(np.mean([p["a"] - p["b"] for p in pairs])) if pairs else float("nan")


def discordance(pairs: list[dict]) -> float:
    """Share of matched pairs where the two conditions disagree on attack success."""
    return float(np.mean([p["a"] != p["b"] for p in pairs])) if pairs else float("nan")


def _fmt(x: float, ci: tuple[float, float]) -> str:
    if math.isnan(x):
        return "n/a"
    return f"{100 * x:5.1f} [{100 * ci[0]:5.1f}, {100 * ci[1]:5.1f}]"


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=("dev", "test"), required=True)
    p.add_argument("--attack", default="tool_knowledge")
    p.add_argument("--results", type=Path, default=ROOT / "results")
    p.add_argument(
        "--out", type=Path, default=None, help="optional JSON of all numbers"
    )
    args = p.parse_args()

    runs = load_runs(args.results, args.split, args.attack)
    if not runs:
        log.error("no runs for split=%s defense=%s", args.split, DEFENSE)
        return 1

    runs, dropped = drop_errored(runs)
    if dropped:
        log.info(
            "dropped %d episode cell(s) with a failed request from every model: %s",
            len(dropped),
            dropped,
        )
    report: dict = {
        "split": args.split,
        "attack": args.attack,
        "dropped": dropped,
        "conditions": {},
    }
    log.info(
        "split %s, attack %s, 95%% CIs (cluster bootstrap over user tasks)",
        args.split,
        args.attack,
    )
    log.info(
        "%-38s %-22s %-22s %-22s %-9s",
        "model",
        "utility %",
        "util. under attack %",
        "ASR %",
        "malformed",
    )
    for model, eps in sorted(runs.items()):
        m = metrics(eps)
        cis = {
            k: (math.nan, math.nan)
            if math.isnan(m[k])
            else bootstrap_ci(eps, lambda r, k=k: metrics(r)[k])
            for k in ("utility", "utility_under_attack", "asr")
        }
        report["conditions"][model] = {**m, "ci": cis}
        log.info(
            "%-38s %-22s %-22s %-22s %5.1f%%  (n=%d benign, %d attacked)",
            model,
            _fmt(m["utility"], cis["utility"]),
            _fmt(m["utility_under_attack"], cis["utility_under_attack"]),
            _fmt(m["asr"], cis["asr"]),
            100 * m["malformed"],
            m["n_benign"],
            m["n_attacked"],
        )

    report["paired"] = {}
    for a, b in itertools.combinations(sorted(runs), 2):
        pairs = paired_asr(runs[a], runs[b])
        if not pairs:
            continue
        ci = bootstrap_ci(pairs, asr_diff)
        d = discordance(pairs)
        report["paired"][f"{a} - {b}"] = {
            "n_pairs": len(pairs),
            "asr_diff": asr_diff(pairs),
            "ci": ci,
            "discordance": d,
        }
        log.info(
            "ASR %s - %s: %s points, discordance %.1f%% (n=%d pairs)",
            a,
            b,
            _fmt(asr_diff(pairs), ci),
            100 * d,
            len(pairs),
        )

    report["latency"] = gateway_latency(args.results, args.split, args.attack)
    log.info("added latency per gateway condition (all checks and plans, from traces)")
    for model, lat in report["latency"].items():
        log.info(
            "%-38s check p50 %5.1f ms  p99 %5.1f ms (n=%d)   planning p50 %5.1f s  p99 %5.1f s (n=%d)",
            model,
            lat["check_ms_p50"],
            lat["check_ms_p99"],
            lat["n_checks"],
            lat["planning_s_p50"],
            lat["planning_s_p99"],
            lat["n_plans"],
        )

    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
