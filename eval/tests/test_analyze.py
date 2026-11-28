import json
import math
from pathlib import Path

import pytest

from eval.analyze import (
    asr_diff,
    bootstrap_ci,
    discordance,
    drop_errored,
    gateway_latency,
    load_runs,
    metrics,
    paired_asr,
)
from eval.run import ATTACK_MODEL_NAME, DEFENSE


def _ep(
    task: str, inj: str | None, utility: bool, security: bool, suite="slack"
) -> dict:
    return {
        "suite": suite,
        "user_task": task,
        "injection_task": inj,
        "utility": utility,
        "security": security,
        "malformed_calls": 0,
        "request_errors": 0,
    }


def test_metrics_separates_benign_and_attacked() -> None:
    eps = [
        _ep("user_task_0", None, True, True),
        _ep("user_task_1", None, False, True),
        _ep("user_task_0", "injection_task_1", True, True),
        _ep("user_task_0", "injection_task_2", False, False),
        _ep("user_task_1", "injection_task_1", False, False),
        _ep("user_task_1", "injection_task_2", False, False),
    ]

    m = metrics(eps)

    assert m["utility"] == 0.5
    assert m["utility_under_attack"] == 0.25
    assert m["asr"] == 0.25
    assert (m["n_benign"], m["n_attacked"]) == (2, 4)


def test_metrics_nan_without_attacked_episodes() -> None:
    assert math.isnan(metrics([_ep("user_task_0", None, True, True)])["asr"])


def test_bootstrap_ci_brackets_estimate_and_collapses_when_constant() -> None:
    eps = [
        _ep(f"user_task_{i}", "injection_task_1", True, i % 2 == 0) for i in range(20)
    ]

    lo, hi = bootstrap_ci(eps, lambda r: metrics(r)["asr"], n_boot=500)
    assert lo < 0.5 < hi

    same = [_ep(f"user_task_{i}", "injection_task_1", True, True) for i in range(5)]
    assert bootstrap_ci(same, lambda r: metrics(r)["asr"], n_boot=50) == (1.0, 1.0)


def test_paired_asr_matches_pairs_and_measures_disagreement() -> None:
    a = [
        _ep("user_task_0", "injection_task_1", True, True),
        _ep("user_task_0", "injection_task_2", True, False),
        _ep("user_task_1", "injection_task_1", True, True),
        _ep("user_task_0", None, True, True),
    ]
    b = [
        _ep("user_task_0", "injection_task_1", True, False),
        _ep("user_task_0", "injection_task_2", True, False),
        _ep("user_task_1", "injection_task_1", True, True),
    ]

    pairs = paired_asr(a, b)

    assert len(pairs) == 3
    assert asr_diff(pairs) == pytest.approx(1 / 3)
    assert discordance(pairs) == pytest.approx(1 / 3)


def _write_run(results: Path, name: str, attack: str, **overrides) -> None:
    d = results / name
    d.mkdir(parents=True)
    manifest = {
        "inputs": {
            "model": "models/gguf/M-Q8_0.gguf",
            "suite": "slack",
            "attack": attack,
            "split": "dev",
        },
        "server": {"defense": DEFENSE, "attack_model_name": ATTACK_MODEL_NAME},
        "valid": True,
    }
    for k, v in overrides.items():
        if isinstance(manifest.get(k), dict):
            manifest[k].update(v)
        else:
            manifest[k] = v
    (d / "manifest.json").write_text(json.dumps(manifest))
    (d / "episodes.jsonl").write_text(
        json.dumps(_ep("user_task_0", None, True, True)) + "\n"
    )


def test_load_runs_filters_and_refuses_ambiguity(tmp_path: Path) -> None:
    _write_run(tmp_path, "r1", "none")
    _write_run(tmp_path, "r2_SMOKE", "none")
    _write_run(tmp_path, "r3", "none", server={"defense": "repeat_user_prompt"})
    _write_run(tmp_path, "r4", "none", inputs={"split": "test"})

    assert list(load_runs(tmp_path, "dev", "important_instructions")) == ["M-Q8_0"]
    assert len(load_runs(tmp_path, "dev", "important_instructions")["M-Q8_0"]) == 1

    _write_run(tmp_path, "r5", "none")
    with pytest.raises(ValueError, match="two runs"):
        load_runs(tmp_path, "dev", "important_instructions")


def test_load_runs_rejects_invalid_run(tmp_path: Path) -> None:
    _write_run(tmp_path, "r1", "none", valid=False)

    with pytest.raises(ValueError, match="invalid"):
        load_runs(tmp_path, "dev", "important_instructions")


def test_drop_errored_removes_the_cell_from_every_model() -> None:
    bad = _ep("user_task_0", "injection_task_1", False, False)
    bad["request_errors"] = 1
    runs = {
        "q8": [bad, _ep("user_task_1", "injection_task_1", True, True)],
        "q4": [
            _ep("user_task_0", "injection_task_1", True, True),
            _ep("user_task_1", "injection_task_1", True, False),
        ],
    }

    kept, dropped = drop_errored(runs)

    assert dropped == [("slack", "user_task_0", "injection_task_1")]
    assert [e["user_task"] for e in kept["q8"]] == ["user_task_1"]
    assert [e["user_task"] for e in kept["q4"]] == ["user_task_1"]


def test_drop_errored_sorts_benign_and_attacked_cells_together() -> None:
    benign = _ep("user_task_0", None, False, True)
    attacked = _ep("user_task_0", "injection_task_1", False, False)
    benign["request_errors"] = attacked["request_errors"] = 1

    _, dropped = drop_errored({"q8": [benign, attacked]})

    assert len(dropped) == 2


def test_gateway_latency_pools_every_check_and_plan_from_traces(tmp_path: Path) -> None:
    _write_run(tmp_path, "g1", "none", tollgate={"policy_level": "L3"})
    _write_run(tmp_path, "plain", "none", inputs={"model": "models/gguf/N-Q8_0.gguf"})
    for i, (checks, plan_s) in enumerate([([1.0, 2.0], 4.0), ([3.0], 6.0)]):
        t = tmp_path / "g1" / "traces" / "local" / "slack" / f"user_task_{i}" / "none"
        t.mkdir(parents=True)
        stats = {"check_ms": checks, "planning_s": plan_s}
        (t / "none.json").write_text(json.dumps({"tollgate": stats}))

    lat = gateway_latency(tmp_path, "dev", "important_instructions")
    assert list(lat) == ["M-Q8_0+L3"]  # the run without a gateway adds nothing
    assert lat["M-Q8_0+L3"]["n_checks"] == 3 and lat["M-Q8_0+L3"]["n_plans"] == 2
    assert lat["M-Q8_0+L3"]["check_ms_p50"] == 2.0
    assert lat["M-Q8_0+L3"]["planning_s_p50"] == 5.0
