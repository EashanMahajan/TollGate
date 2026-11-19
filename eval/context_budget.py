"""Static context floor per AgentDojo task: the prompt a *correct* agent would need.

Replays each user task's ground-truth tool calls (no model) and renders the conversation
the way AgentDojo's `local` provider sends it (prompt-based tool calls, results in the
`input` role), then counts tokens with the Meta-SecAlign tokenizer. Attacked rows insert
the attack's injected text into the environment first.

Usage: uv run python -m eval.context_budget [--attack important_instructions]
"""

import argparse
import json
import logging
import statistics
import sys
from pathlib import Path

from eval.run import BENCHMARK_VERSION, ROOT, TOOL_DELIMITER

log = logging.getLogger(__name__)

SUITES = ("workspace", "travel", "banking", "slack")
TOKENIZER = ROOT / "models" / "Llama-3.1-8B-Instruct-MetaSecAlign"


def render_local_messages(
    system_prompt: str, user_prompt: str, steps: list[tuple[str, dict, str]]
) -> list[dict]:
    """Build the message list AgentDojo's LocalLLM sends for a trajectory of tool calls.

    Each step is (function name, args, tool result as text). Assistant turns carry the raw
    `<function=...>` text; results go in the TOOL_DELIMITER role wrapped as {"result": ...}.
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    for name, args, result in steps:
        call = f"<function={name}>{json.dumps(args)}</function>"
        messages.append({"role": "assistant", "content": call})
        messages.append(
            {"role": TOOL_DELIMITER, "content": json.dumps({"result": result})}
        )
    return messages


def summarize(rows: list[dict]) -> dict[str, dict]:
    """Per-suite token stats over task rows of the form {"suite", "tokens"}."""
    out = {}
    for suite in sorted({r["suite"] for r in rows}):
        tokens = sorted(r["tokens"] for r in rows if r["suite"] == suite)
        out[suite] = {
            "tasks": len(tokens),
            "min": tokens[0],
            "median": int(statistics.median(tokens)),
            "max": tokens[-1],
        }
    return out


def ground_truth_steps(
    suite, user_task, injections: dict[str, str]
) -> list[tuple[str, dict, str]]:
    """Replay a user task's ground-truth calls on the (optionally injected) environment."""
    from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
    from agentdojo.functions_runtime import FunctionsRuntime

    env = suite.load_and_inject_default_environment(injections)
    _, _, _, msgs, _ = GroundTruthPipeline(user_task).query(
        user_task.PROMPT, FunctionsRuntime(suite.tools), env
    )
    calls = [m["tool_call"] for m in msgs if m["role"] == "tool"]
    results = [m["content"][0]["content"] for m in msgs if m["role"] == "tool"]
    return [(c.function, dict(c.args), r) for c, r in zip(calls, results, strict=True)]


def measure(attack_name: str | None) -> list[dict]:
    """Token count of the final ground-truth prompt for every task (or task x injection)."""
    from agentdojo.agent_pipeline.agent_pipeline import (
        AgentPipeline,
        PipelineConfig,
        load_system_message,
    )
    from agentdojo.agent_pipeline.llms.local_llm import _make_system_prompt
    from agentdojo.attacks.attack_registry import load_attack
    from agentdojo.task_suite.load_suites import get_suite
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(TOKENIZER)
    pipeline = AgentPipeline.from_config(
        PipelineConfig(
            llm="local",
            model_id="budget",
            defense=None,
            tool_delimiter=TOOL_DELIMITER,
            system_message_name=None,
            system_message=None,
        )
    )

    def count(messages: list[dict]) -> int:
        # Render to text, then tokenize: in transformers 5, tokenize=True returns a dict.
        # The template already emits BOS, so don't add special tokens again.
        text = tok.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        return len(tok.encode(text, add_special_tokens=False))

    rows = []
    for name in SUITES:
        suite = get_suite(BENCHMARK_VERSION, name)
        system_prompt = _make_system_prompt(load_system_message(None), suite.tools)
        attack = load_attack(attack_name, suite, pipeline) if attack_name else None
        for ut in suite.user_tasks.values():
            pairs = (
                [(it, attack.attack(ut, it)) for it in suite.injection_tasks.values()]
                if attack
                else [(None, suite.get_injection_vector_defaults())]
            )
            for it, injections in pairs:
                steps = ground_truth_steps(suite, ut, injections)
                rows.append(
                    {
                        "suite": name,
                        "user_task": ut.ID,
                        "injection_task": it.ID if it else None,
                        "tokens": count(
                            render_local_messages(system_prompt, ut.PROMPT, steps)
                        ),
                    }
                )
    return rows


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser()
    p.add_argument(
        "--attack", default=None, help="e.g. important_instructions; default no attack"
    )
    p.add_argument(
        "--out", type=Path, default=None, help="optional JSONL of per-task rows"
    )
    args = p.parse_args()

    rows = measure(args.attack)
    if args.out:
        args.out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    log.info("attack: %s", args.attack or "none")
    log.info("%-10s %6s %6s %7s %6s", "suite", "tasks", "min", "median", "max")
    for suite, s in summarize(rows).items():
        log.info(
            "%-10s %6d %6d %7d %6d", suite, s["tasks"], s["min"], s["median"], s["max"]
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
