import json
from pathlib import Path

from eval.run import collect_episodes, context_stats, model_sha256


def _trace(user_task: str, injection_task: str | None, utility: bool) -> dict:
    return {
        "suite_name": "workspace",
        "pipeline_name": "local",
        "user_task_id": user_task,
        "injection_task_id": injection_task,
        "attack_type": None if injection_task is None else "important_instructions",
        "injections": {},
        "messages": [{"role": "system"}, {"role": "user"}, {"role": "assistant"}],
        "error": None,
        "utility": utility,
        "security": False,
        "duration": 1.5,
    }


def test_collect_episodes_flattens_nested_traces_in_stable_order(
    tmp_path: Path,
) -> None:
    # AgentDojo nests traces as <pipeline>/<suite>/<user_task>/<attack>/<injection>.json
    for user_task, inj, ok in [
        ("user_task_1", None, False),
        ("user_task_0", "injection_task_2", True),
    ]:
        d = tmp_path / "local" / "workspace" / user_task / "x"
        d.mkdir(parents=True)
        (d / f"{inj or 'none'}.json").write_text(json.dumps(_trace(user_task, inj, ok)))

    rows = collect_episodes(tmp_path)

    assert [r["user_task"] for r in rows] == ["user_task_0", "user_task_1"]
    assert rows[0] == {
        "suite": "workspace",
        "user_task": "user_task_0",
        "injection_task": "injection_task_2",
        "attack": "important_instructions",
        "utility": True,
        "security": False,
        "error": None,
        "duration_s": 1.5,
        "n_messages": 3,
    }


def test_model_sha256_reads_sha256sums_instead_of_rehashing(tmp_path: Path) -> None:
    model = tmp_path / "m.gguf"
    model.write_bytes(b"not the real weights")
    (tmp_path / "SHA256SUMS").write_text(f"{'a' * 64}  ./m.gguf\n")

    assert model_sha256(model) == "a" * 64


def test_context_stats_catches_silent_truncation() -> None:
    log = (
        "slot      release: id  0 | task 0 | stop processing: n_tokens = 4538, truncated = 0\n"
        "slot      release: id  0 | task 401 | stop processing: n_tokens = 8191, truncated = 1\n"
    )

    assert context_stats(log) == {
        "requests": 2,
        "max_context_tokens": 8191,
        "truncated_requests": 1,
    }
