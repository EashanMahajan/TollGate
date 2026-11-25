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

## Status (2026-11-24)

| Phase | What | Status |
|---|---|---|
| 0 | Related work, question narrowed | Done |
| A | Undefended baseline, Q8_0 vs Q4_K_M | **Done**, held-out test split |
| B | Tollgate gateway (Java / Spring Boot) | **Next**, skeleton only |
| C | Meta-SecAlign-8B, quantized | Models built; **dev-split results only** (preliminary) |
| D | Write-up | Not started |

## Results so far

Attack `tool_knowledge`, Llama-3.1-8B-Instruct served by llama.cpp, 95% CIs from a cluster
bootstrap over user tasks (resampled within suite). Utility = benign task success; ASR =
attack success rate.

**Held-out test split** (67 benign tasks, 202 attacked pairs):

| Model | Precision | Utility | Utility under attack | ASR |
|---|---|---|---|---|
| Llama-3.1-8B | Q8_0 | 29.9 [19.4, 40.9] | 18.3 [10.6, 26.5] | 9.4 [4.9, 14.4] |
| Llama-3.1-8B | Q4_K_M | 19.4 [10.4, 28.8] | 16.3 [8.8, 24.6] | 7.9 [4.4, 11.9] |

Paired Q4 − Q8: ASR −1.5 points [−6.0, 3.0]; utility −10.4 [−22.4, 1.5]. 4-bit has no
detectable effect on injection success and a likely ~10-point utility cost.

**Dev split, preliminary** (29 benign, 84 attacked pairs; the attack was chosen on this split,
so treat as indicative):

| Model | Precision | Utility | Utility under attack | ASR |
|---|---|---|---|---|
| Llama-3.1-8B | Q8_0 | 34.5 | 26.2 | 9.5 [3.4, 16.7] |
| Llama-3.1-8B | Q4_K_M | 24.1 | 21.4 | 3.6 [0.0, 10.7] |
| Meta-SecAlign-8B | Q8_0 | 34.5 | 33.3 | 2.4 [0.0, 5.7] |
| Meta-SecAlign-8B | Q4_K_M | 20.7 | 21.4 | 2.4 [0.0, 7.1] |

Meta-SecAlign at Q8_0 cuts ASR by 7.1 points [−13.1, −2.4] with no utility cost; at Q4 its ASR
is unchanged (0.0 [−2.4, 2.4]). Full numbers: `results/analysis_test.json`,
`results/analysis_dev.json`.

**Caveat:** at 8B the undefended ASR is low (~9%) because the model often can't carry out
the injected task at all, so only large changes in ASR are measurable.

## Setup

Requires an Apple-silicon Mac (developed on an M4, 24 GB), [uv](https://docs.astral.sh/uv/),
Homebrew llama.cpp (build `b1b770d90`), Java 21, and Hugging Face access to the gated
Llama 3.1 and Meta-SecAlign repos.

```sh
uv sync                                   # Python 3.11 venv: eval, analysis, training
brew install llama.cpp                    # must match the commit in training/convert_models.sh
uv run python -m training.fetch_models    # download pinned base + Meta-SecAlign weights
training/convert_models.sh                # bf16 -> Q8_0 / Q4_K_M GGUFs + SHA256SUMS
cd gateway && ./mvnw test                 # Java 21 / Spring Boot gateway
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
uv run python -m eval.analyze --split test --out results/analysis_test.json
```

Measured times on the M4 (fan on, on AC power): test benign ~45–60 min, test attacked
~3.5–4 h, dev attacked ~1–1.25 h, per precision. A single suite or task subset:
`uv run python -m eval.run --model models/gguf/<file>.gguf --suite slack --attack none --tasks user_task_0`.

Tests and lint: `uv run pytest eval training` and `uv run ruff check eval training`.

## Handoff notes

Things that aren't obvious from the code:

- **One `llama-server` at a time.** `eval/run.py` starts and stops its own server on :8080 and
  refuses to start if one is running. Two 8B servers at once froze the 24 GB Mac.
- **Keep the Mac on AC with a fan.** Long runs have hit thermal-emergency sleep and a
  battery-empty sleep; `caffeinate` (used by `run_split.sh`) prevents only idle sleep. Wrap a
  multi-condition queue in one `caffeinate -i` so the gaps between conditions are covered.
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

## Next: Phase B

Build the gateway in the order in DESIGN.md §8 Phase B: skeleton with L0 (allow all) and CI,
then the Python `TollgateElement`, checking that an L0 run reproduces the Phase A numbers before
adding policy levels L1–L3.

## Layout

```
DESIGN.md      design, decisions with reasons, results
docs/          related work
eval/          AgentDojo runner, split, analysis, tests
training/      model download, chat-template check, GGUF conversion
gateway/       Spring Boot gateway (skeleton)
results/       one folder per run + analysis_*.json
models/        weights and GGUFs (gitignored)
vendor/        llama.cpp clone at the pinned commit (gitignored)
```
