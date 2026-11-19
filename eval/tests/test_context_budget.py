import json

from eval.context_budget import render_local_messages, summarize


def test_render_local_messages_matches_local_llm_format() -> None:
    msgs = render_local_messages("SYS", "do it", [("get_x", {"a": 1}, "x: 2")])

    assert msgs == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "do it"},
        {"role": "assistant", "content": '<function=get_x>{"a": 1}</function>'},
        {"role": "input", "content": json.dumps({"result": "x: 2"})},
    ]


def test_summarize_reports_per_suite_min_median_max() -> None:
    rows = [
        {"suite": "banking", "tokens": 100},
        {"suite": "banking", "tokens": 300},
        {"suite": "banking", "tokens": 200},
        {"suite": "slack", "tokens": 50},
    ]

    assert summarize(rows) == {
        "banking": {"tasks": 3, "min": 100, "median": 200, "max": 300},
        "slack": {"tasks": 1, "min": 50, "median": 50, "max": 50},
    }
