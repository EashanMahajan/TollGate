#!/usr/bin/env bash
# Convert the downloaded models to GGUF (bf16, then Q8_0 + Q4_K_M) with one pinned llama.cpp
# commit. Rerunnable: finished files are skipped; outputs are written to .tmp and renamed on
# success, so a file under its final name is always complete.
#
# Prereqs: uv run python -m training.fetch_models; vendor/llama.cpp cloned at $LLAMA_COMMIT;
#          Homebrew llama.cpp built from the same commit (provides llama-quantize/llama-server).
# Usage:   training/convert_models.sh
set -euo pipefail

LLAMA_COMMIT=b1b770d90
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENDOR="$ROOT/vendor/llama.cpp"
OUT="$ROOT/models/gguf"
MODELS=(Llama-3.1-8B-Instruct Llama-3.1-8B-Instruct-MetaSecAlign)

# Convert, quantize and serve must all come from one llama.cpp version.
[[ "$(git -C "$VENDOR" rev-parse --short=9 HEAD)" == "$LLAMA_COMMIT" ]] \
  || { echo "vendor/llama.cpp is not at $LLAMA_COMMIT" >&2; exit 1; }
llama-server --version 2>&1 | grep -q "commit $LLAMA_COMMIT" \
  || { echo "Homebrew llama.cpp is not built from $LLAMA_COMMIT" >&2; exit 1; }

mkdir -p "$OUT"
for name in "${MODELS[@]}"; do
  bf16="$OUT/$name-bf16.gguf"
  if [[ ! -f "$bf16" ]]; then
    # Ephemeral env with the commit's own pinned requirements; the project env is untouched.
    uv run --no-project --python 3.11 \
      --with-requirements "$VENDOR/requirements/requirements-convert_hf_to_gguf.txt" \
      python "$VENDOR/convert_hf_to_gguf.py" "$ROOT/models/$name" --outtype bf16 --outfile "$bf16.tmp"
    mv "$bf16.tmp" "$bf16"
  fi
  for quant in Q8_0 Q4_K_M; do
    out="$OUT/$name-$quant.gguf"
    if [[ -f "$out" ]]; then continue; fi
    llama-quantize "$bf16" "$out.tmp" "$quant"
    mv "$out.tmp" "$out"
  done
done

(cd "$OUT" && shasum -a 256 ./*.gguf > SHA256SUMS && cat SHA256SUMS)
