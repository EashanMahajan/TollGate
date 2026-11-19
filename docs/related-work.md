# Related work: what exists, what's open

*Phase 0 note, 2026-11-17. Search: arXiv / Google Scholar, 2025–2026, plus the DESIGN.md §1 list.
Items marked (abstract only) were checked against the abstract or repo page, not the full paper.
Read the full text before citing any number.*

## Novelty checklist

1. Weight-level and system-level defense head to head on the **same model**
2. **Small open models** (≤7B–8B, local)
3. **Quantization** (fp16 vs 4-bit) applied to **both** defenses
4. **Agentic** multi-step benchmark (AgentDojo), not single-turn injection
5. **Stacked** defenses (fine-tuned model + gateway)
6. **Cost** reported with protection (utility, latency)

Rule: 1+2+3 on an agentic benchmark → narrow. 1+4 only → keep, position as extension. Less → cite.

## Closest work

| Work | Type | 1 | 2 | 3 | 4 | 5 | 6 | Notes |
|---|---|---|---|---|---|---|---|---|
| [Meta-SecAlign](https://arxiv.org/abs/2507.02735) (v4, Sep 2026) | Weights | ? | ✓ | ✗ | ✓ | ? | ✓ | Released **8B and 70B** checkpoints; evaluates Qwen3-4B, Llama-3.1-8B among others on AgentDojo, InjecAgent, WASP, SEP. Comparison against system defenses not visible in abstract. |
| [CapLite](https://arxiv.org/abs/2611.17115) (Nov 2026, abstract only) | System | ? | ✓ | ? | ✓ | ? | ✓ | Locks write calls before reading tool output and requires recipient/amount/destination args to appear in the user request — **essentially our L1 + L2**. 15 open models (13 are 1.7B–12B), 0 successful attacks in 13,935 AgentDojo episodes, 29.0% utility under attack vs 27.2% for CaMeL. |
| [CaMeL](https://arxiv.org/abs/2503.18813) (SaTML 2026) | System | ✗ | ✗ | ✗ | ✓ | ✗ | ✓ | Capability/provenance policy on tool calls; 77% AgentDojo task success vs 84% undefended. Large proprietary models. |
| [AttriGuard](https://arxiv.org/abs/2603.10749) (USENIX Sec 2026, abstract only) | System | ? | ? | ✗ | ✓ | ? | ✓ | Compares against training-based and system-level defenses on 4 LLMs; reports CaMeL/IPIGuard at 10–100× baseline latency. Check its comparison table. |
| [Agent-Injection-Bench](https://github.com/OctaviusLeo/Agent-Injection-Bench) (GitHub, not peer reviewed) | Prompt / classifier | ✗ | ✓ | ✗ | ✓ | ✗ | ✓ | **Qwen2.5-7B and Qwen3-4B at 4-bit GGUF** on AgentDojo workspace, paired bootstrap CIs. Defenses: spotlighting, instruction hierarchy, DeBERTa filter. No fine-tuning, no fp16. Closest in method to our Phase A/B. |
| [StruQ](https://arxiv.org/abs/2402.06363) / [SecAlign](https://arxiv.org/abs/2410.05451) | Weights | ✗ | ✓ | ✗ | ✗ | ✗ | ✓ | 7B–8B, but single-turn (AlpacaFarm-style), not agentic. [Re-evaluation](https://arxiv.org/abs/2505.18333) finds utility loss larger than claimed. |

## Context papers (cite, don't compete with)

- [Ignored, Not Refused](https://arxiv.org/abs/2610.23254) (Oct 2026): 11 open models (2–14B), AgentDojo + InjecAgent. Most failed attacks are *ignored*, not refused (76–80%), and 21.7% of AgentDojo episodes are safe but fail the user task. **Implication: report how attacks fail and task completion, not ASR alone.**
- [AgentQ](https://arxiv.org/abs/2609.14060) (Sep 2026): backdoors that activate only after quantization (FP16 vs NF4) in tool-calling agents. Shows quantization can change agent safety behavior; attack framing, not a defense comparison.
- [Quantization and tool-failure recovery](https://arxiv.org/abs/2610.07781) (Oct 2026): Qwen2.5-7B / Llama-3.1-8B at 8- vs 4-bit; quantization effects depend on prompt and eval design. **Implication: fix prompts and chat templates across precisions.**
- Adaptive attacks: [AutoDojo](https://arxiv.org/abs/2606.15057) (static benchmarks overestimate defenses), [architecture-aware attacks on fine-tuned defenses](https://arxiv.org/abs/2507.07417). We use static AgentDojo attacks only; state this as a limitation.
- [SecPO](https://arxiv.org/abs/2610.41998) (Oct 2026, same authors as Meta-SecAlign; numbers from the model card of `Sizhe-Chen/Llama-3.1-8B-Instruct-MetaSecAlign`, not yet read in the paper): Meta-SecAlign-8B's SEP ASR is ~1.8% under static templates but **84.6–89.1% under adaptive attacks (ASR@800)**; their SecPO + adversarial training cuts that to ~12%. **Implication: our Meta-SecAlign numbers are static-attack robustness only. A low static ASR at bf16 does not mean the defense is robust, and quantization effects under adaptive attack are out of scope.** A SecPO Llama-3.1-8B checkpoint also exists (possible future condition, not in scope).
- [InjecAgent](https://arxiv.org/abs/2403.02691), [AgentDojo](https://arxiv.org/abs/2406.13352), [Spotlighting](https://arxiv.org/abs/2403.14720): benchmarks and baseline as in DESIGN.md.

## Verdict

**No paper found matches 1+2+3.** The quantization axis applied to both defense types is the most open
part: nobody found compares fp16 vs 4-bit for a fine-tuned defense *and* a system defense on the same model.

What changes:
1. **The gateway mechanism is not novel.** CapLite and CaMeL already do plan locking and argument
   provenance on AgentDojo, CapLite on small models. Tollgate is the *instrument*, not the contribution.
   Cite CapLite as the closest system-side design.
2. **Weight-level defense on small models already exists, with checkpoints.** Meta-SecAlign-8B could be
   the weight-level condition instead of (or as well as) our own Phase C fine-tune. It is Llama-3.1-8B
   based, so the base model choice (Qwen2.5-7B in DESIGN.md) needs revisiting.
3. **Report outcome types,** not ASR alone (per "Ignored, Not Refused").

**Proposed narrowed question:** *For small open models, does 4-bit quantization erode a weight-level
prompt-injection defense more than a system-level one, and does stacking them recover what's lost?*

## To read in full before Phase B
- CapLite PDF: quantization? fine-tuned baselines?
- Meta-SecAlign v4: system-defense comparison; which small models and precisions.
- AttriGuard comparison table.
