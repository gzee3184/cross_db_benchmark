#!/usr/bin/env bash
# run_ablation_refine_gate_n1315.sh
# Full N=1,315 BIRD Ablation: Refinement Loop Gating Invariant on Qwen3.6-27B-FP8.
# Compares:
#   Arm A: Gated Refine (LM_REFINE_GATE=1, shipped baseline)
#   Arm B: Ungated Refine (Refine executed on EVERY query)
#   Arm C: No Refine (--refine-loop False)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

echo "=========================================================================="
echo ">>> [ABLATION A3] Full N=1315 Refine Loop Gating Ablation Suite"
echo ">>> Model: Qwen3.6-27B-FP8 (Local via SGLang)"
echo "=========================================================================="

# 1. Arm B: Ungated Refine (Every query)
UNGATED_DIR="eval/results/ablation_refine_ungated_n1315"
mkdir -p "$UNGATED_DIR"

if [ -f "$UNGATED_DIR/pipeline_nim_v2_n1315_test.json" ]; then
    echo ">>> [Arm B] Full results already exist at $UNGATED_DIR/pipeline_nim_v2_n1315_test.json. Skipping generation."
else
    RESUME_ARG=""
    if [ -f "$UNGATED_DIR/checkpoint.partial.json" ]; then
        echo ">>> [Arm B] Found existing checkpoint at $UNGATED_DIR/checkpoint.partial.json. Resuming remaining queries..."
        RESUME_ARG="--resume-from $UNGATED_DIR/checkpoint.partial.json"
    else
        echo ">>> [Arm B] Launching Ungated Refine (LM_REFINE_GATE=0)..."
    fi

    bash scripts/run_with_sglang.sh -- \
        env LM_DISABLE_THINKING=1 LM_REFINE_GATE=0 \
        ./venv/bin/python3 src/test_gorilla/test_enhanced_pipeline.py \
            --provider local \
            --tool-schema v2 \
            --split test \
            --seed 42 \
            --all \
            --bird-only-discovery \
            --multi-candidate \
            --mc-dual-emit-reference-sql \
            --t1-w3b-cheat-tool \
            --concurrency 8 \
            --output-dir "$UNGATED_DIR" \
            $RESUME_ARG
fi

# Locate output file (whether direct n1315 or merged resume output)
UNGATED_OUTPUT=$(ls -t "$UNGATED_DIR"/pipeline_nim_v2_n*_test.json 2>/dev/null | head -n 1 || echo "$UNGATED_DIR/pipeline_nim_v2_n1315_test.json")
if [ -f "$UNGATED_OUTPUT" ]; then
    echo ">>> Scoring Arm B on $UNGATED_OUTPUT..."
    ./venv/bin/python3 eval/scripts/score_official.py "$UNGATED_OUTPUT"
fi

# 2. Arm C: No Refinement Loop
NOREFINE_DIR="eval/results/ablation_no_refine_n1315"
mkdir -p "$NOREFINE_DIR"

if [ -f "$NOREFINE_DIR/pipeline_nim_v2_n1315_test.json" ]; then
    echo ">>> [Arm C] Full results already exist at $NOREFINE_DIR/pipeline_nim_v2_n1315_test.json. Skipping generation."
else
    RESUME_ARG_C=""
    if [ -f "$NOREFINE_DIR/checkpoint.partial.json" ]; then
        echo ">>> [Arm C] Found existing checkpoint at $NOREFINE_DIR/checkpoint.partial.json. Resuming remaining queries..."
        RESUME_ARG_C="--resume-from $NOREFINE_DIR/checkpoint.partial.json"
    else
        echo ">>> [Arm C] Launching No Refine (--refine-loop False)..."
    fi

    bash scripts/run_with_sglang.sh -- \
        env LM_DISABLE_THINKING=1 \
        ./venv/bin/python3 src/test_gorilla/test_enhanced_pipeline.py \
            --provider local \
            --tool-schema v2 \
            --split test \
            --seed 42 \
            --all \
            --bird-only-discovery \
            --multi-candidate \
            --mc-dual-emit-reference-sql \
            --t1-w3b-cheat-tool \
            --concurrency 8 \
            --output-dir "$NOREFINE_DIR" \
            $RESUME_ARG_C
fi

NOREFINE_OUTPUT=$(ls -t "$NOREFINE_DIR"/pipeline_nim_v2_n*_test.json 2>/dev/null | head -n 1 || echo "$NOREFINE_DIR/pipeline_nim_v2_n1315_test.json")
if [ -f "$NOREFINE_OUTPUT" ]; then
    echo ">>> Scoring Arm C on $NOREFINE_OUTPUT..."
    ./venv/bin/python3 eval/scripts/score_official.py "$NOREFINE_OUTPUT"
fi

echo "=========================================================================="
echo ">>> Ablation A3 Complete. Comparing Scored Results:"
echo ">>> Gated (Shipped): eval/results/full_n1315_thinkingoff_refinegate_translatorfixed/official_scored.json"
echo ">>> Ungated:         $UNGATED_DIR/official_scored.json"
echo ">>> No Refine:       $NOREFINE_DIR/official_scored.json"
echo "=========================================================================="
