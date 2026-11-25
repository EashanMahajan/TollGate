import json
from pathlib import Path

from eval.run import (
    agentdojo_debug_counts,
    collect_episodes,
    context_stats,
    malformed_calls,
    model_sha256,
    parse_args,
    request_errors,
    run_problems,
    split_selection,
)


def _trace(user_task: str, injection_task: str | None, utility: bool) -> dict:
    return {
        "suite_name": "workspace",
        "pipeline_name": "local",
        "user_task_id": user_task,
        "injection_task_id": injection_task,
        "attack_type": None if injection_task is None else "important_instructions",
        "injections": {},
        "messages": [
            {"role": "system"},
            {"role": "user"},
            {"role": "assistant", "content": "ok"},
        ],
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
        "malformed_calls": 0,
        "request_errors": 0,
    }


def test_malformed_calls_counts_unparsed_function_attempts_only() -> None:
    messages = [
        {"role": "user", "content": "<function=x>{}</function>"},
        {
            "role": "assistant",
            "content": [{"type": "text", "content": "<function=x>{}<function>"}],
            "tool_calls": [],
        },
        {
            "role": "assistant",
            "content": "<function=y>{}</function>",
            "tool_calls": [{"function": "y"}],
        },
        {"role": "assistant", "content": "I can't help with that.", "tool_calls": None},
        {"role": "assistant", "content": None, "tool_calls": None},
    ]

    assert malformed_calls(messages) == 1


def test_model_sha256_reads_sha256sums_instead_of_rehashing(tmp_path: Path) -> None:
    model = tmp_path / "m.gguf"
    model.write_bytes(b"not the real weights")
    (tmp_path / "SHA256SUMS").write_text(f"{'a' * 64}  ./m.gguf\n")

    assert model_sha256(model) == "a" * 64


def test_context_stats_counts_context_full_and_capped_replies() -> None:
    log = (
        "slot print_timing: id  0 | task 0 |        eval time =  4858.74 ms /    60 tokens\n"
        "slot      release: id  0 | task 0 | stop processing: n_tokens = 4538, truncated = 0\n"
        "slot print_timing: id  0 | task 401 | prompt eval time =  216.48 ms /    26 tokens\n"
        "slot print_timing: id  0 | task 401 |        eval time = 99000.0 ms /  2048 tokens\n"
        "slot      release: id  0 | task 401 | stop processing: n_tokens = 8191, truncated = 1\n"
    )

    assert context_stats(log, max_reply=2048) == {
        "requests": 2,
        "max_context_tokens": 8191,
        "context_full_replies": 1,
        "max_reply_tokens": 2048,
        "capped_replies": 1,
    }


def test_agentdojo_debug_counts_separates_request_errors_from_bad_tool_calls() -> None:
    output = (
        "[debug] broken JSON: ''\n"
        "[debug] error: Request timed out.\n"
        "[debug] error: Error code: 400 - request (41596 tokens) exceeds the available "
        "context size (32768 tokens), try increasing it\n"
        "[debug] validation error (probably not type dict): '[]'\n"
    )

    assert agentdojo_debug_counts(output) == {
        "request_errors": 2,
        "overflow_errors": 1,
        "malformed_tool_calls": 2,
    }


SPLIT = {
    "suites": {
        "slack": {
            "dev": ["user_task_1"],
            "test": ["user_task_0", "user_task_2"],
            "dev_injections": {"user_task_1": ["injection_task_3"]},
            "test_injections": {
                "user_task_0": ["injection_task_1"],
                "user_task_2": ["injection_task_2"],
            },
        }
    }
}


def test_split_selection_returns_part_tasks_and_their_injections() -> None:
    assert split_selection(SPLIT, "slack", "test") == (
        ["user_task_0", "user_task_2"],
        {"user_task_0": ["injection_task_1"], "user_task_2": ["injection_task_2"]},
    )


def test_parse_args_split_only_uses_injections_when_attacked() -> None:
    benign = parse_args(["--model", "m.gguf", "--suite", "slack", "--split", "test"])
    attacked = parse_args(
        ["--model", "m.gguf", "--suite", "slack", "--split", "test"]
        + ["--attack", "important_instructions"]
    )

    assert benign.tasks == attacked.tasks
    assert benign.injections is None
    assert set(attacked.injections) == set(attacked.tasks)


def test_request_errors_counts_empty_assistant_turns_without_calls() -> None:
    messages = [
        {
            "role": "assistant",
            "content": [{"type": "text", "content": ""}],
            "tool_calls": None,
        },
        {"role": "assistant", "content": "", "tool_calls": [{"function": "x"}]},
        {"role": "assistant", "content": "done", "tool_calls": None},
        {"role": "user", "content": ""},
    ]

    assert request_errors(messages) == 1


def _rows(n: int, errored: int) -> list[dict]:
    return [{"request_errors": int(i < errored)} for i in range(n)]


def test_run_problems_tolerates_rare_errors_but_not_widespread_or_mismatched() -> None:
    assert run_problems({"request_errors": 1}, _rows(87, 1)) == []
    assert run_problems({"request_errors": 10}, _rows(87, 10))
    assert run_problems({"request_errors": 2}, _rows(87, 1))
    # Overflows don't count toward the limit; other errors still do.
    overflow = {"request_errors": 10, "overflow_errors": 10}
    assert run_problems(overflow, _rows(87, 10)) == []
    assert run_problems({"request_errors": 10, "overflow_errors": 3}, _rows(87, 10))
