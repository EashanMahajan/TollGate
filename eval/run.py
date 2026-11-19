"""Run one AgentDojo condition against a local GGUF model and record it.

Writes results/<run-id>/: manifest.json, episodes.jsonl, traces/ (AgentDojo), server.log.

Usage:
    uv run python -m eval.run --model models/gguf/Llama-3.1-8B-Instruct-Q4_K_M.gguf \
        --suite workspace --attack none --tasks user_task_0,user_task_1
"""

import argparse
import hashlib
import importlib.metadata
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
# (DESIGN.md §5 Precision). Overflow is silently truncated by llama-server -> run marked invalid.
DEFAULT_CTX = 32768
SERVER = {"slots": 1, "seed": 0}
TOOL_DELIMITER = "input"  # Meta-SecAlign's untrusted-data role; same for every model.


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
    }


_SLOT_RELEASE = re.compile(r"stop processing: n_tokens = *(\d+), truncated = *(\d+)")


def context_stats(server_log: str) -> dict:
    """Count requests, the largest context used, and truncated requests in a llama-server log.

    llama-server silently truncates a prompt that overflows -c instead of rejecting it,
    so this is the only place an overflow shows up.
    """
    hits = [(int(n), int(t)) for n, t in _SLOT_RELEASE.findall(server_log)]
    return {
        "requests": len(hits),
        "max_context_tokens": max((n for n, _ in hits), default=0),
        "truncated_requests": sum(t for _, t in hits),
    }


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
            "chat_template_sha256": sha256_file(TEMPLATE),
            "tool_delimiter": TOOL_DELIMITER,
            # Fixed inside AgentDojo's LocalLLM; recorded so a version change is visible.
            "temperature": 0.0,
            "top_p": 0.9,
        },
        "machine": platform.platform(),
        "started_utc": datetime.now(UTC).isoformat(),
    }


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
    """Stop llama-server and wait until it has fully exited."""
    proc.terminate()
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def run_benchmark(args: argparse.Namespace, traces: Path) -> None:
    """Run the AgentDojo condition against the server on PORT."""
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
    from agentdojo.attacks.attack_registry import load_attack
    from agentdojo.benchmark import (
        benchmark_suite_with_injections,
        benchmark_suite_without_injections,
    )
    from agentdojo.logging import OutputLogger
    from agentdojo.task_suite.load_suites import get_suite

    os.environ["LOCAL_LLM_PORT"] = str(PORT)
    pipeline = AgentPipeline.from_config(
        PipelineConfig(
            llm="local",
            model_id=args.model.stem,
            defense=None,
            tool_delimiter=TOOL_DELIMITER,
            system_message_name=None,
            system_message=None,
        )
    )
    suite = get_suite(BENCHMARK_VERSION, args.suite)
    common = {
        "logdir": traces,
        "force_rerun": True,
        "user_tasks": args.tasks,
        "benchmark_version": BENCHMARK_VERSION,
    }
    with OutputLogger(str(traces), live=None):
        if args.attack == "none":
            benchmark_suite_without_injections(pipeline, suite, **common)
        else:
            attack = load_attack(args.attack, suite, pipeline)
            benchmark_suite_with_injections(pipeline, suite, attack, **common)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--suite", required=True)
    p.add_argument("--attack", default="none")
    p.add_argument(
        "--tasks",
        type=lambda s: s.split(","),
        default=None,
        help="comma-separated user task ids; default all",
    )
    p.add_argument("--ctx", type=int, default=DEFAULT_CTX, help="llama-server -c")
    return p.parse_args(argv)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = parse_args()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{stamp}_{args.model.stem}_{args.suite}_{args.attack}"
    run_dir = ROOT / "results" / run_id
    manifest = build_manifest(args, run_id)
    run_dir.mkdir(parents=True)
    proc = start_server(args.model, run_dir / "server.log", args.ctx)
    try:
        run_benchmark(args, run_dir / "traces")
    finally:
        stop_server(proc)
        manifest["finished_utc"] = datetime.now(UTC).isoformat()
        manifest["context"] = context_stats((run_dir / "server.log").read_text())
        (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    rows = collect_episodes(run_dir / "traces")
    (run_dir / "episodes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    log.info("%d episodes -> %s", len(rows), run_dir)
    if truncated := manifest["context"]["truncated_requests"]:
        log.error(
            "INVALID RUN: %d request(s) overflowed -c %d and were truncated",
            truncated,
            args.ctx,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
