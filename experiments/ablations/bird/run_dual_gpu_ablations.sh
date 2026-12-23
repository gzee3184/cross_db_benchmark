#!/usr/bin/env bash
# Dual-GPU Ablation Matrix Runner on 2x Blackwell GPUs
# GPU 0: Port 30000 -> Arm 2: --no-values, then Arm 4: --no-adaptive --no-rerank
# GPU 1: Port 30001 -> Arm 3: --no-kg

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GORILLA_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$GORILLA_DIR"

mkdir -p logs/dual_gpu_ablations
mkdir -p eval/results/ablation_no_values_n200
mkdir -p eval/results/ablation_no_kg_n200
mkdir -p eval/results/ablation_no_adaptive_rerank_n200

echo "============================================================"
echo "LAUNCHING DUAL-GPU ABLATION SUITE ON 2x BLACKWELL GPUS"
echo "GPU 0: --no-values (Port 30000)"
echo "GPU 1: --no-kg (Port 30001)"
echo "Started at: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"

# Function for Worker on GPU 0
run_gpu0() {
    echo "[GPU 0] Starting Ablation Arm 2: --no-values on Port 30000..."
    SGLANG_PORT=30000 SGLANG_GPU=0 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_gpu0_novalues" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --n 200 --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-values \
            --out eval/results/ablation_no_values_n200/ \
        2>&1 | tee logs/dual_gpu_ablations/arm2_no_values.log

    # Score Arm 2
    echo "[GPU 0] Scoring Arm 2: --no-values..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/ablation_no_values_n200/pipeline_*.json 2>&1 | tee logs/dual_gpu_ablations/score_arm2.log

    # Run Arm 4 on GPU 0
    echo "[GPU 0] Starting Ablation Arm 4: --no-adaptive --no-rerank on Port 30000..."
    SGLANG_PORT=30000 SGLANG_GPU=0 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_gpu0_noadaptive" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --n 200 --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-adaptive --no-rerank \
            --out eval/results/ablation_no_adaptive_rerank_n200/ \
        2>&1 | tee logs/dual_gpu_ablations/arm4_no_adaptive_rerank.log

    # Score Arm 4
    echo "[GPU 0] Scoring Arm 4: --no-adaptive --no-rerank..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/ablation_no_adaptive_rerank_n200/pipeline_*.json 2>&1 | tee logs/dual_gpu_ablations/score_arm4.log
}

# Function for Worker on GPU 1
run_gpu1() {
    echo "[GPU 1] Starting Ablation Arm 3: --no-kg on Port 30001..."
    SGLANG_PORT=30001 SGLANG_GPU=1 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_gpu1_nokg" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --n 200 --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-kg \
            --out eval/results/ablation_no_kg_n200/ \
        2>&1 | tee logs/dual_gpu_ablations/arm3_no_kg.log

    # Score Arm 3
    echo "[GPU 1] Scoring Arm 3: --no-kg..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/ablation_no_kg_n200/pipeline_*.json 2>&1 | tee logs/dual_gpu_ablations/score_arm3.log
}

# Launch both workers in parallel in background
run_gpu0 &
PID_GPU0=$!

run_gpu1 &
PID_GPU1=$!

echo "Worker GPU 0 PID: $PID_GPU0"
echo "Worker GPU 1 PID: $PID_GPU1"

# Wait for both workers
wait "$PID_GPU0"
wait "$PID_GPU1"

echo "============================================================"
echo "DUAL-GPU ABLATION SUITE COMPLETED AT $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"
