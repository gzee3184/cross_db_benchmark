#!/usr/bin/env bash
# Run Leftover N=219 Queries for --ungated Refinement Ablation on GPU 1
# Then merge with N=1315 test split to create full N=1534 dataset and score official BIRD EX.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GORILLA_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$GORILLA_DIR"

export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$HOME/.cache}"
export TVM_FFI_CACHE_DIR="${TVM_FFI_CACHE_DIR:-$XDG_CACHE_HOME/tvm-ffi}"
export TORCH_EXTENSIONS_DIR="${TORCH_EXTENSIONS_DIR:-$XDG_CACHE_HOME/torch_extensions}"
export TMPDIR="${TMPDIR:-/tmp}"
export TEMP="${TEMP:-$TMPDIR}"
export TMP="${TMP:-$TMPDIR}"
mkdir -p "$XDG_CACHE_HOME" "$TVM_FFI_CACHE_DIR" "$TMPDIR" logs/full_ablations
mkdir -p eval/results/full_ablation_ungated_leftover219
mkdir -p eval/results/full_ablation_ungated_n1534_all

echo "============================================================"
echo "LAUNCHING UNGATED REFINEMENT ABLATION ON GPU 1 (Port 30001)"
echo "Started at: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"

# Check for checkpoint resume
RESUME_ARG=""
if [ -f "eval/results/full_ablation_ungated_leftover219/checkpoint.partial.json" ]; then
    echo ">>> Found existing checkpoint at eval/results/full_ablation_ungated_leftover219/checkpoint.partial.json. Resuming..."
    RESUME_ARG="--resume-from eval/results/full_ablation_ungated_leftover219/checkpoint.partial.json"
fi

# Worker on GPU 1: --ungated leftover
SGLANG_PORT=30001 SGLANG_GPU=1 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_leftover_ungated" \
bash scripts/run_with_sglang.sh -- \
    env LM_DISABLE_THINKING=1 LM_REFINE_GATE=0 \
    venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
        --provider local \
        --tool-schema v2 \
        --split leftover \
        --seed 42 \
        --all \
        --bird-only-discovery \
        --multi-candidate \
        --mc-dual-emit-reference-sql \
        --t1-w3b-cheat-tool \
        --concurrency 8 \
        --output-dir eval/results/full_ablation_ungated_leftover219/ \
        $RESUME_ARG \
    2>&1 | tee logs/full_ablations/arm_ungated_leftover219.log

echo ">>> Merging N=1315 + N=219 -> N=1534 for --ungated..."
LEFTOVER_FILE=$(ls -t eval/results/full_ablation_ungated_leftover219/pipeline_*.json | head -n 1)
venv/bin/python eval/scripts/merge_pipeline_results.py \
    --file-a eval/results/ablation_refine_ungated_n1315/pipeline_nim_v2_n16_test.json \
    --file-b "$LEFTOVER_FILE" \
    --out eval/results/full_ablation_ungated_n1534_all/pipeline_ungated_n1534_all.json

echo ">>> Scoring full N=1534 official BIRD EX for --ungated..."
venv/bin/python eval/scripts/bird_ex_v2.py \
    eval/results/full_ablation_ungated_n1534_all/pipeline_ungated_n1534_all.json \
    2>&1 | tee logs/full_ablations/score_ungated_n1534.log

echo "============================================================"
echo "UNGATED FULL-N ABLATION COMPLETED AT $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"
