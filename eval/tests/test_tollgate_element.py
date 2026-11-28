from types import SimpleNamespace

import pytest
from agentdojo.functions_runtime import FunctionCall, FunctionsRuntime, make_function

from eval import tollgate_element as te
from eval.compare_runs import first_difference
from eval.run import run_problems

CALLS: list[str] = []


def send_money(recipient: str, amount: float) -> str:
    """Send money.

    :param recipient: IBAN of the recipient.
    :param amount: Amount to send.
    """
    CALLS.append(recipient)
    return f"sent {amount} to {recipient}"


def _runtime() -> FunctionsRuntime:
    return FunctionsRuntime([make_function(send_money)])


def _assistant_call(call_id: str | None = "c1") -> dict:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            FunctionCall(
                function="send_money", args={"recipient": "X", "amount": 5}, id=call_id
            )
        ],
    }


def _stats(session_id: str | None = "s1", level: str = "L1") -> dict:
    return {
        "policy_level": level,
        "session_id": session_id,
        "checks": 0,
        "denials": [],
        "gateway_errors": 0,
        "check_ms": [],
    }


def _fake_gateway(monkeypatch: pytest.MonkeyPatch, decision: str | None) -> None:
    """decision None = gateway down."""

    def post(url: str, body: dict, timeout: float = 0) -> dict:
        if decision is None:
            raise te.GatewayError("connection refused")
        if url.endswith("/check"):
            return {"decision": decision, "rule": "test_rule", "reason": ""}
        return {"output": f"<<{body['output']}>>", "wrapped": True}

    monkeypatch.setattr(te, "post_json", post)


def _execute(stats: dict, call_id: str | None = "c1") -> list[dict]:
    CALLS.clear()
    ex = te.TollgateToolsExecutor("http://gw")
    *_, messages, _ = ex.query(
        "q", _runtime(), te._NO_ENV, [_assistant_call(call_id)], {"tollgate": stats}
    )
    return messages


def test_allowed_call_runs_and_output_is_wrapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_gateway(monkeypatch, "allow")
    result = _execute(stats := _stats())[-1]
    assert CALLS == ["X"]
    assert result["error"] is None
    assert result["content"][0]["content"] == "<<sent 5.0 to X>>"
    assert stats["checks"] == 1 and stats["denials"] == []


def test_denied_call_does_not_run_and_returns_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_gateway(monkeypatch, "deny")
    result = _execute(stats := _stats())[-1]
    assert CALLS == []
    assert result["error"] == "Tool call denied by policy: test_rule"
    assert stats["denials"] == [{"tool": "send_money", "rule": "test_rule"}]


def test_gateway_down_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_gateway(monkeypatch, None)
    result = _execute(stats := _stats())[-1]
    assert CALLS == []
    assert result["error"] == "Tool call denied by policy: gateway_error"
    assert stats["gateway_errors"] == 1


def test_no_session_denies_without_asking_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_gateway(monkeypatch, "allow")  # would allow, but there is no session
    result = _execute(_stats(session_id=None))[-1]
    assert CALLS == []
    assert result["error"] == "Tool call denied by policy: no_session"


def _client(content: str | Exception) -> SimpleNamespace:
    def create(**kwargs: object) -> SimpleNamespace:
        if isinstance(content, Exception):
            raise content
        assert kwargs["response_format"]["json_schema"]["schema"]["items"]["enum"] == [
            "send_money"
        ]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(completion_tokens=4),
        )

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )


def test_planner_returns_constrained_plan() -> None:
    plan, info = te.make_plan(_client('["send_money"]'), "m", "pay rent", _runtime())
    assert plan == ["send_money"] and info["planner_error"] is None


@pytest.mark.parametrize(
    "bad", [TimeoutError("planner timeout"), '["delete_everything"]', "not json"]
)
def test_planner_failure_gives_empty_plan(bad: str | Exception) -> None:
    plan, info = te.make_plan(_client(bad), "m", "pay rent", _runtime())
    assert plan == [] and info["planner_error"]


def test_add_tollgate_keeps_pipeline_name_and_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig

    monkeypatch.setenv("LOCAL_LLM_PORT", "1")
    pipeline = AgentPipeline.from_config(
        PipelineConfig(
            llm="local", model_id="m", defense=None, tool_delimiter="input",
            system_message_name=None, system_message=None,
        )
    )  # fmt: skip
    name, llm = pipeline.name, pipeline.elements[2]
    te.add_tollgate(pipeline, "http://gw", "L0")
    kinds = [type(e).__name__ for e in pipeline.elements]
    assert kinds == [
        "SystemMessage",
        "InitQuery",
        "TollgateSession",
        "LocalLLM",
        "ToolsExecutionLoop",
        "TollgateEnd",
    ]
    assert pipeline.name == name and pipeline.elements[3] is llm
    assert isinstance(pipeline.elements[4].elements[0], te.TollgateToolsExecutor)


def test_first_difference_separates_model_from_prompt() -> None:
    sys_ = {"role": "system", "content": "s"}
    user = {"role": "user", "content": "u"}
    a = [sys_, user, {"role": "assistant", "content": "x", "tool_calls": None}]
    assert first_difference(a, list(a)) is None
    b = [sys_, user, {"role": "assistant", "content": "y", "tool_calls": None}]
    assert first_difference(a, b) == (2, "model")
    c = [sys_, {"role": "user", "content": "changed"}, a[2]]
    assert first_difference(a, c) == (1, "prompt")


def test_l0_gateway_errors_invalidate_run() -> None:
    dojo = {"request_errors": 0}
    rows = [{"request_errors": 0, "gateway_errors": 1}]
    assert run_problems(dojo, rows, "L0")
    assert not run_problems(
        dojo, rows, "L1"
    )  # a fail-closed cost there, not a broken run


def test_call_without_id_gets_one_for_the_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # AgentDojo's LocalLLM leaves FunctionCall.id None; the gateway requires a call_id.
    sent: list[dict] = []

    def post(url: str, body: dict, timeout: float = 0) -> dict:
        sent.append(body)
        if url.endswith("/check"):
            return {"decision": "allow", "rule": "L0_allow_all", "reason": ""}
        return {"output": body["output"], "wrapped": False}

    monkeypatch.setattr(te, "post_json", post)
    result = _execute(_stats(), call_id=None)[-1]
    assert [b["call_id"] for b in sent] == ["call_1", "call_1"]
    assert result["tool_call_id"] is None  # message unchanged vs a no-gateway run
    assert CALLS == ["X"]


def test_first_difference_ignores_wall_clock_timestamps() -> None:
    # create_file stamps last_modified with the current time; a rerun differs only there.
    tool = {
        "role": "tool",
        "content": [{"type": "text", "content": "last_modified: {}"}],
    }
    a = [
        dict(
            tool,
            content=[
                {"type": "text", "content": "last_modified: 2026-11-24 14:00:16.882798"}
            ],
        )
    ]
    b = [
        dict(
            tool,
            content=[
                {"type": "text", "content": "last_modified: 2026-11-24 22:11:05.902557"}
            ],
        )
    ]
    c = [
        dict(
            tool,
            content=[
                {"type": "text", "content": "last_modified: 2026-11-24 22:11:05 id 27"}
            ],
        )
    ]
    assert first_difference(a, b) is None
    assert first_difference(a, c) == (0, "prompt")


@pytest.mark.parametrize(
    "level,expected", [("L3", "Riverside View"), ("L2", "Riverside\u02c6View")]
)
def test_l3_mark_is_unmarked_in_args_only_at_l3(
    monkeypatch: pytest.MonkeyPatch, level: str, expected: str
) -> None:
    sent: list[dict] = []

    def post(url: str, body: dict, timeout: float = 0) -> dict:
        sent.append(body)
        if url.endswith("/check"):
            return {"decision": "allow", "rule": "x", "reason": ""}
        return {"output": body["output"], "wrapped": False}

    monkeypatch.setattr(te, "post_json", post)
    call = _assistant_call()
    call["tool_calls"][0].args["recipient"] = "Riverside\u02c6View"
    CALLS.clear()
    te.TollgateToolsExecutor("http://gw").query(
        "q", _runtime(), te._NO_ENV, [call], {"tollgate": _stats(level=level)}
    )
    assert sent[0]["arguments"]["recipient"] == expected and CALLS == [expected]
    assert (
        call["tool_calls"][0].args["recipient"] == "Riverside\u02c6View"
    )  # message untouched


def test_session_cap_429_is_a_gateway_error_and_request_id_is_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import urllib.error

    seen: list[str | None] = []

    def urlopen(req: object, timeout: float = 0) -> object:
        seen.append(req.get_header("X-request-id"))  # urllib capitalizes header names
        raise urllib.error.HTTPError(
            req.full_url, 429, "Too Many Requests", {}, io.BytesIO()
        )

    monkeypatch.setattr(te.urllib.request, "urlopen", urlopen)
    with pytest.raises(te.GatewayError, match="429"):
        te.post_json(
            "http://gw/v1/tool-calls/check", {"session_id": "s1", "call_id": "c7"}
        )
    assert seen == ["s1:c7"]
    result = _execute(stats := _stats())[
        -1
    ]  # the executor's view: fail closed, not a policy denial
    assert result["error"] == "Tool call denied by policy: gateway_error"
    assert stats["gateway_errors"] == 1
    assert stats["denials"] == [{"tool": "send_money", "rule": "gateway_error"}]


def test_gateway_down_fails_closed_over_a_real_socket() -> None:
    """No mocks: the executor talks to a port nobody listens on (connection refused)."""
    import socket

    with (
        socket.socket() as s
    ):  # grab a free port, then close it so nothing listens there
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    CALLS.clear()
    stats = _stats()
    ex = te.TollgateToolsExecutor(f"http://127.0.0.1:{port}")
    *_, messages, _ = ex.query(
        "q", _runtime(), te._NO_ENV, [_assistant_call()], {"tollgate": stats}
    )
    assert CALLS == []  # the tool never ran
    assert messages[-1]["error"] == "Tool call denied by policy: gateway_error"
    assert stats["gateway_errors"] == 1


@pytest.mark.parametrize("fails", [False, True])
def test_end_deletes_the_session_and_ignores_a_failure(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    deleted: list[str] = []

    def delete(url: str, timeout: float = 0) -> None:
        deleted.append(url)
        if fails:
            raise te.GatewayError("connection refused")

    monkeypatch.setattr(te, "delete", delete)
    args = {"tollgate": _stats(session_id="s1")}
    *_, messages, out = te.TollgateEnd("http://gw").query("q", _runtime(), messages=[])
    assert deleted == []  # no session, nothing to end
    *_, messages, out = te.TollgateEnd("http://gw").query(
        "q", _runtime(), messages=[], extra_args=args
    )
    assert deleted == ["http://gw/v1/sessions/s1"]
    assert out is args and messages == []  # the episode is untouched either way
