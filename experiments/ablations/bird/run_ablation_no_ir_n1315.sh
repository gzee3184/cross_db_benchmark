#!/usr/bin/env bash
# run_ablation_no_ir_n1315.sh
# Full N=1,315 BIRD Ablation: Pure Direct SQL Generation vs. Structured IR on Qwen3.6-27B-FP8.
# Confirms the zero-SFT open-weight syntax/grounding collapse at full benchmark scale.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

OUTPUT_DIR="eval/results/ablation_no_ir_n1315"
mkdir -p "$OUTPUT_DIR"

echo "=========================================================================="
echo ">>> [ABLATION A1] Launching Full N=1315 Direct SQL Generation (No IR)"
echo ">>> Model: Qwen3.6-27B-FP8 (Local via SGLang)"
echo ">>> Output Directory: $OUTPUT_DIR"
echo "=========================================================================="

export LM_DISABLE_THINKING=1

RESUME_ARGS=()
if [[ -f "$OUTPUT_DIR/checkpoint.partial.json" ]]; then
    echo ">>> Found existing checkpoint at $OUTPUT_DIR/checkpoint.partial.json. Resuming..."
    RESUME_ARGS=(--resume-from "$OUTPUT_DIR/checkpoint.partial.json")
fi

# Launch using the SGLang runner wrapper
bash scripts/run_with_sglang.sh -- \
    ./venv/bin/python3 src/test_gorilla/test_enhanced_pipeline.py \
        --provider local \
        --tool-schema v2 \
        --split test \
        --seed 42 \
        --all \
        --bird-only-discovery \
        --multi-candidate \
        --multi-candidate-specs scripts/mc_specs_no_ir_local.json \
        --t1-w3b-cheat-tool \
        --concurrency 8 \
        "${RESUME_ARGS[@]}" \
        --output-dir "$OUTPUT_DIR"

echo ">>> Direct SQL generation run complete. Scoring with official scorer..."

./venv/bin/python3 eval/scripts/score_official.py "$OUTPUT_DIR/pipeline_nim_v2_n1315_test.json"

echo ">>> Done. Official scored results saved to $OUTPUT_DIR/official_scored.json"
