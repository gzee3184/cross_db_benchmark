#!/usr/bin/env bash
# Run Leftover N=219 Queries for Phase 1 Ablations (--no-values & --no-kg) on 2x Blackwell GPUs
# Then automatically merge with N=1315 test split to create full N=1534 runs and score official BIRD EX.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GORILLA_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$GORILLA_DIR"

mkdir -p logs/full_ablations
mkdir -p eval/results/full_ablation_no_values_leftover219
mkdir -p eval/results/full_ablation_no_kg_leftover219
mkdir -p eval/results/full_ablation_no_values_n1534_all
mkdir -p eval/results/full_ablation_no_kg_n1534_all

echo "============================================================"
echo "LAUNCHING LEFTOVER N=219 QUERIES ON 2x BLACKWELL GPUS"
echo "GPU 0: --no-values (Port 30000)"
echo "GPU 1: --no-kg (Port 30001)"
echo "Started at: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"

# Worker on GPU 0: --no-values leftover
run_gpu0() {
    echo "[GPU 0] Starting leftover N=219 queries for --no-values on Port 30000..."
    SGLANG_PORT=30000 SGLANG_GPU=0 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_leftover_novalues" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --all --seed 42 --split leftover \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-values \
            --out eval/results/full_ablation_no_values_leftover219/ \
        2>&1 | tee logs/full_ablations/arm_no_values_leftover219.log

    echo "[GPU 0] Merging N=1315 + N=219 -> N=1534 for --no-values..."
    venv/bin/python eval/scripts/merge_pipeline_results.py \
        --file-a eval/results/full_ablation_no_values_n1315/pipeline_nim_v2_qwen_no_values_n1315_test.json \
        --file-b eval/results/full_ablation_no_values_leftover219/pipeline_*.json \
        --out eval/results/full_ablation_no_values_n1534_all/pipeline_no_values_n1534_all.json

    echo "[GPU 0] Scoring full N=1534 official BIRD EX for --no-values..."
    venv/bin/python eval/scripts/bird_ex_v2.py \
        eval/results/full_ablation_no_values_n1534_all/pipeline_no_values_n1534_all.json \
        2>&1 | tee logs/full_ablations/score_no_values_n1534.log
}

# Worker on GPU 1: --no-kg leftover
run_gpu1() {
    echo "[GPU 1] Starting leftover N=219 queries for --no-kg on Port 30001..."
    SGLANG_PORT=30001 SGLANG_GPU=1 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_leftover_nokg" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --all --seed 42 --split leftover \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-kg \
            --out eval/results/full_ablation_no_kg_leftover219/ \
        2>&1 | tee logs/full_ablations/arm_no_kg_leftover219.log

    echo "[GPU 1] Merging N=1315 + N=219 -> N=1534 for --no-kg..."
    venv/bin/python eval/scripts/merge_pipeline_results.py \
        --file-a eval/results/full_ablation_no_kg_n1315/pipeline_nim_v2_qwen_no_kg_n1315_test.json \
        --file-b eval/results/full_ablation_no_kg_leftover219/pipeline_*.json \
        --out eval/results/full_ablation_no_kg_n1534_all/pipeline_no_kg_n1534_all.json

    echo "[GPU 1] Scoring full N=1534 official BIRD EX for --no-kg..."
    venv/bin/python eval/scripts/bird_ex_v2.py \
        eval/results/full_ablation_no_kg_n1534_all/pipeline_no_kg_n1534_all.json \
        2>&1 | tee logs/full_ablations/score_no_kg_n1534.log
}

run_gpu0 &
PID_GPU0=$!

run_gpu1 &
PID_GPU1=$!

echo "Worker GPU 0 PID: $PID_GPU0"
echo "Worker GPU 1 PID: $PID_GPU1"

wait "$PID_GPU0"
wait "$PID_GPU1"

echo "============================================================"
echo "ALL LEFTOVER N=219 ABLATIONS AND N=1534 SCORING COMPLETED AT $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"
