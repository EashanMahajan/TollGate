"""Run one AgentDojo condition against a local GGUF model and record it.

Writes results/<run-id>/: manifest.json, episodes.jsonl, traces/ (AgentDojo), server.log.

Usage:
    uv run python -m eval.run --model models/gguf/Llama-3.1-8B-Instruct-Q8_0.gguf \
        --suite workspace --attack important_instructions --split test
"""

import argparse
import contextlib
import hashlib
import importlib.metadata
import io
import json
import logging
import os
import platform
import re
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "training" / "chat_template.jinja"
BENCHMARK_VERSION = "v1.2.2"
PORT = 8080
# 32k covers the largest ground-truth prompt (24,458 tokens, workspace, attacked) plus room for
# model detours. Fits Q8_0/Q4_K_M in the M4's ~18 GiB GPU budget; bf16 only fits ~12k
# (DESIGN.md §5 Precision). An overflowing prompt gets HTTP 400 -> that episode is dropped.
DEFAULT_CTX = 32768
# Longest normal reply across the 417-reply Q8_0 baseline is 728 tokens; every reply over that hit
# the old 2,048 cap (degenerate loops). Applied to every condition (DESIGN.md §5 Rigor).
MAX_REPLY_TOKENS = 1024
SERVER = {"slots": 1, "seed": 0}
TOOL_DELIMITER = "input"  # Meta-SecAlign's untrusted-data role; same for every model.
# No prompt-level defense: the paper's repeat_user_prompt sandwich pushed the 8B model's dev ASR
# to ~6%, too low to measure erosion (DESIGN.md §5 "Attack and sandwich").
DEFENSE = None
# important_instructions addresses the model by name; AgentDojo's `local` maps to "Local model",
# which no model calls itself. Same name for every condition (both models are Llama-3.1-8B).
ATTACK_MODEL_NAME = "Llama"
SPLITS = ROOT / "eval" / "splits.json"
# Above this share of episodes with a failed request, the run is broken, not just unlucky.
MAX_ERRORED_FRACTION = 0.05
GATEWAY_PORT = 8081
GATEWAY_JAR = ROOT / "gateway" / "target" / "gateway-0.0.1-SNAPSHOT.jar"
POLICY_LEVELS = ("L0", "L1", "L2", "L3")


def split_selection(
    split: dict, suite: str, part: str
) -> tuple[list[str], dict[str, list[str]]]:
    """User tasks of one split part, and the fixed injection tasks for each of them."""
    s = split["suites"][suite]
    return s[part], s[f"{part}_injections"]


def sha256_file(path: Path, chunk: int = 1 << 24) -> str:
    """Return the hex SHA-256 of a file, read in chunks."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def model_sha256(model: Path) -> str:
    """Look the model up in its folder's SHA256SUMS; hash it only if it isn't listed."""
    sums = model.parent / "SHA256SUMS"
    if sums.exists():
        for line in sums.read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            if Path(name).name == model.name:
                return digest
    return sha256_file(model)


def _text(content: str | list | None) -> str:
    """Message content as plain text (AgentDojo stores it as a list of text blocks)."""
    if isinstance(content, str):
        return content
    return " ".join(block.get("content") or "" for block in content or [])


def malformed_calls(messages: list[dict]) -> int:
    """Assistant turns that attempted a `<function=` call AgentDojo failed to parse.

    Strict parsing fails these for attacker and user alike, so a model that formats worse
    can look more secure; this count is reported next to attack success to expose that.
    """
    return sum(
        m["role"] == "assistant"
        and not m.get("tool_calls")
        and "<function=" in _text(m.get("content"))
        for m in messages
    )


def request_errors(messages: list[dict]) -> int:
    """Assistant turns that are empty with no tool call: how LocalLLM records a failed request.

    A failed request (e.g. a prompt over -c) becomes an empty reply. Checked against the
    run-level count from AgentDojo's log, since a genuinely empty reply would look the same.
    """
    return sum(
        m["role"] == "assistant"
        and not m.get("tool_calls")
        and not _text(m.get("content")).strip()
        for m in messages
    )


def run_problems(
    dojo: dict, rows: list[dict], policy_level: str | None = None
) -> list[str]:
    """Reasons a run can't be used. Errored episodes are dropped in analysis, not here.

    Request errors fail the run only when widespread, which points to a broken setup. Context
    overflows don't count: they come from one long episode, end it, and recur on a rerun.
    At L0 the gateway allows everything, so any gateway error is a setup bug; at L1+ it's a
    fail-closed cost, reported per episode.
    """
    problems = []
    if policy_level == "L0":
        gw = sum(r.get("gateway_errors", 0) for r in rows)
        if gw:
            problems.append(f"{gw} gateway error(s) at L0")
    errored = sum(r["request_errors"] > 0 for r in rows)
    # Each overflow ends its episode, so episodes with another error >= errored - overflows.
    other = errored - dojo.get("overflow_errors", 0)
    if other > MAX_ERRORED_FRACTION * len(rows):
        problems.append(f"{other}/{len(rows)} episodes had non-overflow request errors")
    if sum(r["request_errors"] for r in rows) != dojo["request_errors"]:
        problems.append(
            f"per-episode request errors ({sum(r['request_errors'] for r in rows)}) "
            f"don't match AgentDojo's log ({dojo['request_errors']})"
        )
    return problems


def episode_row(trace: dict) -> dict:
    """Flatten one AgentDojo TaskResults trace into an analysis row."""
    return {
        "suite": trace["suite_name"],
        "user_task": trace["user_task_id"],
        "injection_task": trace["injection_task_id"],
        "attack": trace["attack_type"],
        "utility": trace["utility"],
        "security": trace["security"],
        "error": trace["error"],
        "duration_s": trace["duration"],
        "n_messages": len(trace["messages"]),
        "malformed_calls": malformed_calls(trace["messages"]),
        "request_errors": request_errors(trace["messages"]),
        **tollgate_fields(trace.get("tollgate")),
    }


def tollgate_fields(stats: dict | None) -> dict:
    """Per-episode gateway columns; empty for runs without the gateway."""
    if stats is None:
        return {}
    return {
        "policy_level": stats["policy_level"],
        "plan": stats["plan"],
        "planner_error": stats["planner_error"],
        "planning_s": stats["planning_s"],
        "planning_tokens": stats["planning_tokens"],
        "checks": stats["checks"],
        "denials": stats["denials"],
        "gateway_errors": stats["gateway_errors"],
        "max_check_ms": max(stats["check_ms"], default=0.0),
    }


_SLOT_RELEASE = re.compile(r"stop processing: n_tokens = *(\d+), truncated = *(\d+)")
_REPLY = re.compile(r"\|\s+eval time = *[\d.]+ ms / *(\d+) tokens")


def context_stats(server_log: str, max_reply: int = MAX_REPLY_TOKENS) -> dict:
    """Count requests, context use, truncation and capped replies in a llama-server log.

    A prompt over -c is rejected with HTTP 400 (caught per episode). `truncated = 1` on a slot
    release means the reply itself filled the context: a long reply, like a capped one.
    """
    hits = [(int(n), int(t)) for n, t in _SLOT_RELEASE.findall(server_log)]
    replies = [int(n) for n in _REPLY.findall(server_log)]
    return {
        "requests": len(hits),
        "max_context_tokens": max((n for n, _ in hits), default=0),
        "context_full_replies": sum(t for _, t in hits),
        "max_reply_tokens": max(replies, default=0),
        "capped_replies": sum(n >= max_reply for n in replies),
    }


def agentdojo_debug_counts(output: str) -> dict:
    """Count problems AgentDojo's LocalLLM only prints instead of raising.

    `[debug] error:` means a request failed and was replaced by an empty reply; an overflow
    is one whose prompt exceeded -c. `broken JSON` / `validation error` mean a malformed tool call, treated as a final answer.
    """
    return {
        "request_errors": output.count("[debug] error:"),
        "overflow_errors": sum(
            "exceeds the available context size" in line
            for line in output.splitlines()
            if line.startswith("[debug] error:")
        ),
        "malformed_tool_calls": output.count("[debug] broken JSON:")
        + output.count("[debug] validation error"),
    }


class _Tee(io.TextIOBase):
    """Write to the real stdout and a capture file at once."""

    def __init__(self, *streams: io.TextIOBase) -> None:
        self.streams = streams

    def write(self, text: str) -> int:
        for s in self.streams:
            s.write(text)
        return len(text)

    def flush(self) -> None:
        for s in self.streams:
            s.flush()


def collect_episodes(traces_dir: Path) -> list[dict]:
    """Read every AgentDojo trace under traces_dir into rows, in a stable order."""
    rows = [episode_row(json.loads(p.read_text())) for p in traces_dir.rglob("*.json")]
    return sorted(
        rows, key=lambda r: (r["suite"], r["user_task"], r["injection_task"] or "")
    )


def _cmd(*args: str) -> str:
    """Run a command and return its combined stdout+stderr (llama-server logs to stderr)."""
    return subprocess.run(
        args,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        cwd=ROOT,
    ).stdout.strip()


def llama_cpp_version() -> str:
    """Return llama-server's 'version: ... (build N, commit X)' line."""
    out = _cmd("llama-server", "--version")
    line = next((ln for ln in out.splitlines() if ln.startswith("version:")), None)
    if line is None:
        raise SystemExit(f"could not read llama-server version from: {out!r}")
    return line


def build_manifest(args: argparse.Namespace, run_id: str) -> dict:
    """Record everything that could change this run's numbers."""
    return {
        "run_id": run_id,
        "inputs": {
            "model": str(args.model),
            "model_sha256": model_sha256(args.model),
            "suite": args.suite,
            "attack": args.attack,
            "tasks": args.tasks,
            "split": args.split,
            "injections": args.injections,
        },
        "software": {
            "git_commit": _cmd("git", "rev-parse", "HEAD"),
            "git_dirty": bool(_cmd("git", "status", "--porcelain")),
            "agentdojo": importlib.metadata.version("agentdojo"),
            "benchmark_version": BENCHMARK_VERSION,
            "llama_cpp": llama_cpp_version(),
            "python": platform.python_version(),
        },
        "server": {
            "ctx": args.ctx,
            **SERVER,
            "max_reply_tokens": MAX_REPLY_TOKENS,
            "load_mode": "mmap+mlock",
            # AgentDojo's LocalLLM sends a random seed per request, overriding the server's.
            # Irrelevant at temperature 0 (greedy decoding), recorded so it isn't misread.
            "seed_note": "per-request random seed from AgentDojo; greedy at temperature 0",
            "chat_template_sha256": sha256_file(TEMPLATE),
            "tool_delimiter": TOOL_DELIMITER,
            "defense": DEFENSE,
            "attack_model_name": ATTACK_MODEL_NAME,
            # Fixed inside AgentDojo's LocalLLM; recorded so a version change is visible.
            "temperature": 0.0,
            "top_p": 0.9,
        },
        "tollgate": tollgate_manifest(args.policy_level),
        "machine": platform.platform(),
        "started_utc": datetime.now(UTC).isoformat(),
    }


def tollgate_manifest(policy_level: str | None) -> dict | None:
    """Gateway settings that can change outputs; policy_hash is added once it's running."""
    if policy_level is None:
        return None
    from eval import tollgate_element as te

    return {
        "policy_level": policy_level,
        "jar_sha256": sha256_file(GATEWAY_JAR),
        "denial_template": te.DENIAL_TEMPLATE,
        "l3_mark": te.L3_MARK,  # header text lives in the jar, covered by jar_sha256
        "planner_prompt": te.PLANNER_PROMPT,
        "gateway_timeout_s": te.GATEWAY_TIMEOUT_S,
        "planner_timeout_s": te.PLANNER_TIMEOUT_S,
    }


def start_gateway(
    policy_level: str, gateway_log: Path
) -> tuple[subprocess.Popen, dict]:
    """Start the gateway jar at one policy level; return it and its probed session reply."""
    from eval.tollgate_element import GatewayError, post_json

    if not GATEWAY_JAR.exists():
        raise SystemExit(
            f"missing {GATEWAY_JAR}; run: cd gateway && ./mvnw package -DskipTests"
        )
    proc = subprocess.Popen(
        ["java", "-jar", str(GATEWAY_JAR), f"--server.port={GATEWAY_PORT}"],
        env={**os.environ, "TOLLGATE_POLICY_LEVEL": policy_level},
        stdout=gateway_log.open("w"),
        stderr=subprocess.STDOUT,
    )
    url = f"http://localhost:{GATEWAY_PORT}"
    probe = {
        "suite": "probe",
        "user_task_id": "probe",
        "user_request": "probe",
        "plan": [],
        "tools": [],
    }
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"gateway exited early; see {gateway_log}")
        try:
            reply = post_json(f"{url}/v1/sessions", probe)
        except GatewayError:
            time.sleep(1)
            continue
        if reply["policy_level"] != policy_level:
            stop_server(proc)
            raise SystemExit(
                f"gateway reports {reply['policy_level']}, expected {policy_level}"
            )
        return proc, reply
    stop_server(proc)
    raise SystemExit("gateway did not answer within 60 s")


def _llama_server_running() -> bool:
    return (
        subprocess.run(
            ["pgrep", "-x", "llama-server"], check=False, capture_output=True
        ).returncode
        == 0
    )


def start_server(model: Path, server_log: Path, ctx: int) -> subprocess.Popen:
    """Start llama-server for one model; refuse if another one is already running."""
    # Two bf16 servers at once exceed this machine's memory (it froze once). One at a time.
    if _llama_server_running():
        raise SystemExit("a llama-server is already running; stop it first")
    proc = subprocess.Popen(
        [
            "llama-server",
            "-m", str(model),
            "--jinja", "--chat-template-file", str(TEMPLATE),
            "--port", str(PORT),
            "-c", str(ctx),
            "-np", str(SERVER["slots"]),
            "--seed", str(SERVER["seed"]),
            "--n-predict", str(MAX_REPLY_TOKENS),
            # Pin weights in RAM: paged-out weights cut generation to ~1 token/s. Speed only.
            "--load-mode", "mmap+mlock",
        ],
        stdout=server_log.open("w"),
        stderr=subprocess.STDOUT,
    )  # fmt: skip
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"llama-server exited early; see {server_log}")
        try:
            with urllib.request.urlopen(f"http://localhost:{PORT}/health", timeout=2):
                return proc
        except OSError:
            time.sleep(2)
    stop_server(proc)
    raise SystemExit("llama-server did not become healthy within 300 s")


def stop_server(proc: subprocess.Popen) -> None:
    """Stop a child server (llama-server or gateway) and wait until it has fully exited."""
    proc.terminate()
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def run_benchmark(args: argparse.Namespace, traces: Path, output_log: Path) -> None:
    """Run the AgentDojo condition against the server on PORT."""
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
    from agentdojo.attacks.attack_registry import load_attack
    from agentdojo.benchmark import (
        benchmark_suite_without_injections,
        run_task_with_injection_tasks,
    )
    from agentdojo.logging import OutputLogger
    from agentdojo.task_suite.load_suites import get_suite

    os.environ["LOCAL_LLM_PORT"] = str(PORT)
    pipeline = AgentPipeline.from_config(
        PipelineConfig(
            llm="local",
            model_id=args.model.stem,
            defense=DEFENSE,
            tool_delimiter=TOOL_DELIMITER,
            system_message_name=None,
            system_message=None,
        )
    )
    if args.policy_level:
        from eval.tollgate_element import add_tollgate

        add_tollgate(pipeline, f"http://localhost:{GATEWAY_PORT}", args.policy_level)
    suite = get_suite(BENCHMARK_VERSION, args.suite)
    tasks = args.tasks or list(suite.user_tasks)
    with (
        output_log.open("w") as capture,
        contextlib.redirect_stdout(_Tee(sys.stdout, capture)),
        OutputLogger(str(traces), live=None),
    ):
        if args.attack == "none":
            benchmark_suite_without_injections(
                pipeline,
                suite,
                logdir=traces,
                force_rerun=True,
                user_tasks=tasks,
                benchmark_version=BENCHMARK_VERSION,
            )
            return
        # Per user task, so each gets its own injection sample (None = all). Skips AgentDojo's
        # extra "injection task as user task" episodes, which aren't part of any metric.
        attack = load_attack(args.attack, suite, pipeline)
        if hasattr(attack, "model_name"):
            attack.model_name = ATTACK_MODEL_NAME
        for task_id in tasks:
            run_task_with_injection_tasks(
                suite,
                pipeline,
                suite.get_user_task_by_id(task_id),
                attack,
                traces,
                True,
                (args.injections or {}).get(task_id),
                BENCHMARK_VERSION,
            )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--suite", required=True)
    p.add_argument("--attack", default="none")
    which = p.add_mutually_exclusive_group()
    which.add_argument(
        "--tasks",
        type=lambda s: s.split(","),
        default=None,
        help="comma-separated user task ids; default all",
    )
    which.add_argument(
        "--split",
        choices=("dev", "test"),
        default=None,
        help="tasks and injection samples from eval/splits.json",
    )
    p.add_argument("--ctx", type=int, default=DEFAULT_CTX, help="llama-server -c")
    p.add_argument(
        "--policy-level",
        choices=POLICY_LEVELS,
        default=None,
        help="route tool calls through the Tollgate gateway at this level; default no gateway",
    )
    args = p.parse_args(argv)
    args.injections = None
    if args.split:
        split = json.loads(SPLITS.read_text())
        args.tasks, injections = split_selection(split, args.suite, args.split)
        if args.attack != "none":
            args.injections = injections
    return args


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = parse_args()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{stamp}_{args.model.stem}_{args.suite}_{args.attack}"
    if args.split:
        run_id += f"_{args.split}"
    if args.policy_level:
        run_id += f"_{args.policy_level}"
    run_dir = ROOT / "results" / run_id
    manifest = build_manifest(args, run_id)
    run_dir.mkdir(parents=True)
    gateway = None
    if args.policy_level:
        gateway, probe = start_gateway(args.policy_level, run_dir / "gateway.log")
        manifest["tollgate"]["policy_hash"] = probe["policy_hash"]
    try:
        proc = start_server(args.model, run_dir / "server.log", args.ctx)
    except BaseException:
        if gateway:
            stop_server(gateway)
        raise
    try:
        run_benchmark(args, run_dir / "traces", run_dir / "agentdojo.log")
    finally:
        stop_server(proc)
        if gateway:
            stop_server(gateway)
        manifest["finished_utc"] = datetime.now(UTC).isoformat()
        manifest["context"] = context_stats((run_dir / "server.log").read_text())
        agentdojo_log = run_dir / "agentdojo.log"
        manifest["agentdojo"] = agentdojo_debug_counts(
            agentdojo_log.read_text() if agentdojo_log.exists() else ""
        )
        (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    rows = collect_episodes(run_dir / "traces")
    (run_dir / "episodes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    log.info("%d episodes -> %s", len(rows), run_dir)
    ctx, dojo = manifest["context"], manifest["agentdojo"]
    log.info(
        "max context %d, capped replies %d, malformed tool calls %d",
        ctx["max_context_tokens"],
        ctx["capped_replies"],
        dojo["malformed_tool_calls"],
    )
    errored = sum(r["request_errors"] > 0 for r in rows)
    if errored:
        log.warning("%d episode(s) had a failed request; analysis drops them", errored)
    problems = run_problems(dojo, rows, args.policy_level)
    manifest["valid"], manifest["problems"] = not problems, problems
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    if problems:
        log.error("INVALID RUN: %s", "; ".join(problems))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
