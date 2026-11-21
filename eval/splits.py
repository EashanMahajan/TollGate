"""Fixed dev/test split of AgentDojo user tasks (DESIGN.md §5 Rigor, "Split and sample size").

Split by user task, stratified by suite, with a fixed seed: ~30% dev, ~70% test. Each test
user task gets a fixed sample of injection tasks, identical across every condition.
Written once to eval/splits.json and never regenerated with different settings.

Usage: uv run python -m eval.splits
"""

import json
import logging
import random
import sys

from eval.run import BENCHMARK_VERSION, ROOT

log = logging.getLogger(__name__)

SPLITS_FILE = ROOT / "eval" / "splits.json"
SEED = 0
DEV_FRACTION = 0.3
INJECTIONS_PER_TASK = 3
SUITES = ("workspace", "travel", "banking", "slack")


def _task_num(task_id: str) -> int:
    """user_task_12 -> 12, so ordering doesn't depend on string sort or dict order."""
    return int(task_id.rsplit("_", 1)[1])


def make_split(
    user_tasks: dict[str, list[str]],
    injection_tasks: dict[str, list[str]],
    seed: int = SEED,
    dev_fraction: float = DEV_FRACTION,
    k: int = INJECTIONS_PER_TASK,
) -> dict:
    """Split each suite's user tasks into dev/test and pick k injection tasks per task.

    One RNG seeded once and consumed in a fixed order (suites as given, tasks numerically
    sorted), so the same inputs always give the same split. Dev picks are drawn after all
    test picks, so adding them left the test split unchanged.
    """
    rng = random.Random(seed)
    suites = {}
    for suite, tasks in user_tasks.items():
        ordered = sorted(tasks, key=_task_num)
        shuffled = rng.sample(ordered, len(ordered))
        n_dev = round(dev_fraction * len(ordered))
        dev = sorted(shuffled[:n_dev], key=_task_num)
        test = sorted(shuffled[n_dev:], key=_task_num)
        injections = sorted(injection_tasks[suite], key=_task_num)
        suites[suite] = {
            "dev": dev,
            "test": test,
            "test_injections": {
                t: sorted(rng.sample(injections, k), key=_task_num) for t in test
            },
        }
    for suite, s in suites.items():
        injections = sorted(injection_tasks[suite], key=_task_num)
        s["dev_injections"] = {
            t: sorted(rng.sample(injections, k), key=_task_num) for t in s["dev"]
        }
    return {
        "seed": seed,
        "dev_fraction": dev_fraction,
        "injections_per_task": k,
        "suites": suites,
    }


def main() -> int:
    from agentdojo.task_suite.load_suites import get_suite

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if SPLITS_FILE.exists():
        log.error(
            "%s exists; the split is fixed. Delete it only on purpose.", SPLITS_FILE
        )
        return 1
    loaded = {s: get_suite(BENCHMARK_VERSION, s) for s in SUITES}
    split = make_split(
        {s: list(su.user_tasks) for s, su in loaded.items()},
        {s: list(su.injection_tasks) for s, su in loaded.items()},
    )
    split = {"benchmark_version": BENCHMARK_VERSION, **split}
    SPLITS_FILE.write_text(json.dumps(split, indent=2) + "\n")

    for s, d in split["suites"].items():
        log.info("%-10s dev %2d  test %2d", s, len(d["dev"]), len(d["test"]))
    n_test = sum(len(d["test"]) for d in split["suites"].values())
    log.info(
        "test: %d benign + %d attacked episodes per condition",
        n_test,
        n_test * INJECTIONS_PER_TASK,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
