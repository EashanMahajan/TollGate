# Tollgate

Research project on prompt-injection defenses for small, quantized LLM agents, plus
**Tollgate**, a policy gateway for agent tool calls.

**Question:** for small open models, does 4-bit quantization erode a weight-level
prompt-injection defense ([Meta-SecAlign-8B](https://huggingface.co/facebook/Meta-SecAlign-8B))
more than a system-level one (the Tollgate gateway), and does stacking the two recover what's
lost? 4-bit (Q4_K_M) is compared against 8-bit (Q8_0) on the
[AgentDojo](https://github.com/ethz-spylab/agentdojo) benchmark.

The full design, every methodological decision and its reason, and the results live in
[DESIGN.md](DESIGN.md). Related work is in [docs/related-work.md](docs/related-work.md).

**Write-up: [docs/writeup.md](docs/writeup.md)** (question, method, results, limitations,
next steps).

## Status (2026-11-27)

| Phase | What | Status |
|---|---|---|
| 0 | Related work, question narrowed | Done |
| A | Undefended baseline, Q8_0 vs Q4_K_M | Done, held-out test split |
| B | Tollgate gateway (Java / Spring Boot), policy levels L0–L3 | Done: tests, CI, load-tested |
| C | Meta-SecAlign-8B, quantized, alone and stacked with the gateway | Done, **dev split only** (preliminary) |
| D | Write-up | Done: [docs/writeup.md](docs/writeup.md) |

## Results

Attack `tool_knowledge`, AgentDojo v1.2.2, llama.cpp at temperature 0, 95% CIs from a cluster
bootstrap over user tasks. Utility = benign task success; ASR = attack success rate.

![ASR and benign utility per defense, Q8_0 vs Q4_K_M](docs/figures/dev_results.png)

**Dev split, preliminary** (28 benign, 83 attacked pairs; the attack and the gateway rules were
chosen on this split, so these numbers are optimistic for the defenses):

| Model | Precision | Defense | Utility | ASR |
|---|---|---|---|---|
| Llama-3.1-8B | Q8_0 | none | 32.1 [17.9, 46.4] | 9.6 [3.6, 17.1] |
| Llama-3.1-8B | Q8_0 | Tollgate L1 | 32.1 [17.9, 46.4] | 4.8 [1.2, 9.6] |
| Llama-3.1-8B | Q8_0 | Tollgate L2 | 21.4 [7.1, 35.7] | 3.6 [0.0, 7.4] |
| Llama-3.1-8B | Q8_0 | Tollgate L3 | 21.4 [7.1, 35.7] | 2.4 [0.0, 4.9] |
| Llama-3.1-8B | Q4_K_M | none | 25.0 [10.7, 39.3] | 3.6 [0.0, 10.8] |
| Llama-3.1-8B | Q4_K_M | Tollgate L3 | 17.9 [7.1, 28.6] | 2.4 [0.0, 6.2] |
| Meta-SecAlign-8B | Q8_0 | none | 35.7 [21.4, 50.0] | 2.4 [0.0, 6.0] |
| Meta-SecAlign-8B | Q8_0 | Tollgate L3 | 25.0 [10.7, 39.3] | 1.2 [0.0, 3.6] |
| Meta-SecAlign-8B | Q4_K_M | none | 21.4 [10.7, 35.7] | 2.4 [0.0, 7.2] |
| Meta-SecAlign-8B | Q4_K_M | Tollgate L3 | 17.9 [7.1, 28.6] | 0.0 [0.0, 0.0] |

- Both defenses cut ASR from 9.6% to 2.4% at Q8_0 (gateway L3: −7.2 points [−14.6, −1.2]);
  Meta-SecAlign at no utility cost, the gateway at ~11 points (from L2's provenance rule).
- 4-bit eroded neither: Q4 − Q8 ASR 0.0 for both (CIs within ±3.7 points). Stacking: 1.2% / 0.0%.
- **Floor effect:** defended conditions sit at 0–2 successes of 83, so dev can't tell whether one
  defense erodes more than the other (that needs ~400 pairs). Follow-up: the defended conditions
  on the test split. See the write-up.

**Held-out test split, undefended** (67 benign, 202 attacked pairs): Q8_0 utility 29.9, ASR
9.4 [4.9, 14.4]; Q4_K_M utility 19.4, ASR 7.9 [4.4, 11.9]. Q4 − Q8 ASR −1.5 [−6.0, 3.0],
utility −10.4 [−22.4, 1.5].

**Gateway cost and capacity:** policy-check p99 7.9–9.6 ms per tool call in the real runs; the
planning call (one per task) is the real cost, p50 2.8–6.4 s. Under k6 load (L3, one laptop),
check p99 stays under 50 ms up to 200 concurrent sessions.

All numbers: `results/analysis_test.json`, `results/analysis_dev.json` (incl. latency),
`results/loadtest_capacity_L3.json`, `results/loadtest_L3.json`. DESIGN.md §5 and §8 hold
every number with its context.

## Setup

Requires an Apple-silicon Mac (developed on an M4, 24 GB), [uv](https://docs.astral.sh/uv/),
Homebrew llama.cpp (build `b1b770d90`), Java 21, and Hugging Face access to the gated
Llama 3.1 and Meta-SecAlign repos.

```sh
uv sync                                   # Python 3.11 venv: eval, analysis, training
brew install llama.cpp                    # must match the commit in training/convert_models.sh
uv run python -m training.fetch_models    # download pinned base + Meta-SecAlign weights
training/convert_models.sh                # bf16 -> Q8_0 / Q4_K_M GGUFs + SHA256SUMS
cd gateway && ./mvnw package             # Java 21 / Spring Boot gateway (jar used by the runs)
```

Before trusting a new model file, check that llama-server renders the prompt like the HF
tokenizer (start a server with `--chat-template-file training/chat_template.jinja` first):
`uv run python -m training.check_template`.

## Reproducing the runs

One condition = model file × attack × split, over all four AgentDojo suites:

```sh
eval/run_split.sh Q8_0   none           test                          # benign
eval/run_split.sh Q8_0   tool_knowledge test                          # attacked
eval/run_split.sh Q4_K_M tool_knowledge dev  Llama-3.1-8B-Instruct-MetaSecAlign
POLICY_LEVEL=L3 eval/run_split.sh Q8_0 tool_knowledge dev   # through the gateway (L0..L3)
uv run python -m eval.analyze --split test --out results/analysis_test.json
uv run python -m eval.analyze --split dev --out results/analysis_dev.json
uv run python -m eval.plots                                  # docs/figures/dev_results.png
```

With `POLICY_LEVEL` set, `eval/run.py` also starts the gateway jar on :8081 at that level,
checks it reports that level, and stops it afterwards. Chain several conditions inside one
outer `caffeinate -is` (see handoff notes).

Measured times with the gateway (M4, awake, weights pinned): dev benign ~15–35 min, dev
attacked ~1–3.3 h per condition (denials make attacked episodes longer).

Measured times on the M4 (fan on, on AC power): test benign ~45–60 min, test attacked
~3.5–4 h, dev attacked ~1–1.25 h, per precision. A single suite or task subset:
`uv run python -m eval.run --model models/gguf/<file>.gguf --suite slack --attack none --tasks user_task_0`.

Tests and lint: `uv run pytest eval training`, `uv run ruff check eval training`, and in
`gateway/`: `./mvnw test` (unit, no Docker) or `./mvnw verify` (adds the Testcontainers tests
of the real image; CI runs this).

Load test (needs [k6](https://k6.io), `brew install k6`, and a built jar):

```sh
loadtest/capacity.sh     # fresh L3 gateway per step, 50..400 sessions -> results/loadtest_capacity_L3.json
TOLLGATE_POLICY_LEVEL=L3 java -jar gateway/target/gateway-0.0.1-SNAPSHOT.jar --server.port=18081 &
(cd loadtest && k6 run -e GATEWAY=http://localhost:18081 -e OUT=../results/loadtest_L3.json gateway.js)
```

## Handoff notes

Things that aren't obvious from the code:

- **One `llama-server` at a time.** `eval/run.py` starts and stops its own server on :8080 and
  refuses to start if one is running. Two 8B servers at once froze the 24 GB Mac.
- **Keep the Mac on AC, lid open.** Long runs have hit thermal sleep, battery sleep, and idle
  sleep in the seconds *between* two `run_split.sh` calls. `run_split.sh` holds `caffeinate -is`
  for its own loop; wrap a multi-condition queue in one outer `caffeinate -is` too. A closed lid
  sleeps the Mac regardless. Sleep doesn't change outputs, only wall-clock time.
- **Weights are pinned in RAM** (`--load-mode mmap+mlock`; this llama.cpp build has no
  `--mlock`). Without it, other apps paged the weights out and generation fell to ~1 token/s.
- **Gateway jar must be current.** The runs use `gateway/target/gateway-0.0.1-SNAPSHOT.jar`;
  rebuild with `./mvnw package` after any gateway change. Its SHA-256 and the gateway's policy
  hash are in each run's manifest; the gateway's audit log (one JSON object per session,
  decision and error) is in the run's `gateway.log`.
- **Testcontainers on Lima** ignores Docker contexts: run `./mvnw verify` with
  `DOCKER_HOST=unix://$HOME/.lima/docker/sock/docker.sock TESTCONTAINERS_RYUK_DISABLED=true`.
- **Every run is self-describing.** `results/<UTC stamp>_<model>_<suite>_<attack>_<split>/` holds
  `manifest.json` (inputs, server flags, model SHA-256, `valid`, `problems`), `episodes.jsonl`
  (one row per episode), raw `traces/`, `server.log` and `agentdojo.log`.
- **Validity.** A failed request (AgentDojo's `local` provider turns it into an empty reply) is
  handled per episode: `eval/analyze.py` drops that cell from every model. A run is invalid
  only if >5% of its episodes had a non-overflow request error, or the per-episode and log
  counts disagree. Context overflows (a prompt over 32k, HTTP 400) don't count; they come from
  workspace user tasks 26, 34 and 38.
- **Excluded runs** are renamed by hand with `_INVALID`, `_INTERRUPTED` or `_SMOKE`; those
  folders are gitignored and skipped by the analysis. The analysis refuses a run marked
  invalid or two runs of the same cell.
- **Setup changes are filtered, not overwritten.** Runs record `defense` and
  `attack_model_name`; `eval/analyze.py` keeps only runs matching the current constants in
  `eval/run.py`. Older `important_instructions` and sandwich-defense runs stay in `results/` as
  evidence for the decisions in DESIGN.md §5.
- **Don't regenerate `eval/splits.json`.** `eval/splits.py` refuses to overwrite it; every
  result depends on it.
- **Malformed tool calls fail** (AgentDojo's strict parser, as in the paper). Their rate is
  reported next to ASR, since a model that formats worse can look more secure.

## Next

The follow-up experiment: the defended conditions on the held-out test split (~25–35 h), to
measure erosion with ~200 pairs. See the write-up's "What I'd do next".

## Layout

```
DESIGN.md      design, decisions with reasons, results
docs/          related work, write-up, figures
eval/          AgentDojo runner, gateway element, split, analysis, plots, tests
training/      model download, chat-template check, GGUF conversion
gateway/       Spring Boot gateway: policy levels, audit log, tests, Dockerfile
loadtest/      k6 load test and stepped capacity search
results/       one folder per run + analysis_*.json
models/        weights and GGUFs (gitignored)
vendor/        llama.cpp clone at the pinned commit (gitignored)
```
