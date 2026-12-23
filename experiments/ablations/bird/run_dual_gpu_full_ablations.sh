#!/usr/bin/env bash
# Full-N Dual-GPU Ablation Suite on 2x Blackwell GPUs
# GPU 0 (Port 30000): --no-values, then --no-adaptive --no-rerank
# GPU 1 (Port 30001): --no-kg, then --no-embedding

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GORILLA_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

cd "$GORILLA_DIR"

mkdir -p logs/full_ablations
mkdir -p eval/results/full_ablation_no_values_n1315
mkdir -p eval/results/full_ablation_no_kg_n1315
mkdir -p eval/results/full_ablation_no_adaptive_rerank_n1315
mkdir -p eval/results/full_ablation_no_embedding_n1315

echo "============================================================"
echo "LAUNCHING FULL-N ABLATIONS ON 2x BLACKWELL GPUS"
echo "GPU 0: --no-values followed by --no-adaptive --no-rerank"
echo "GPU 1: --no-kg followed by --no-embedding"
echo "Started at: $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"

# Worker on GPU 0
run_gpu0() {
    echo "[GPU 0] Starting Full Ablation: --no-values on Port 30000..."
    SGLANG_PORT=30000 SGLANG_GPU=0 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_full_novalues" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --all --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-values \
            --out eval/results/full_ablation_no_values_n1315/ \
        2>&1 | tee logs/full_ablations/arm_no_values.log

    echo "[GPU 0] Scoring --no-values..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/full_ablation_no_values_n1315/pipeline_*.json 2>&1 | tee logs/full_ablations/score_no_values.log

    echo "[GPU 0] Starting Full Ablation: --no-adaptive --no-rerank on Port 30000..."
    SGLANG_PORT=30000 SGLANG_GPU=0 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_full_noadaptive" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --all --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-adaptive --no-rerank \
            --out eval/results/full_ablation_no_adaptive_rerank_n1315/ \
        2>&1 | tee logs/full_ablations/arm_no_adaptive_rerank.log

    echo "[GPU 0] Scoring --no-adaptive --no-rerank..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/full_ablation_no_adaptive_rerank_n1315/pipeline_*.json 2>&1 | tee logs/full_ablations/score_no_adaptive_rerank.log
}

# Worker on GPU 1
run_gpu1() {
    echo "[GPU 1] Starting Full Ablation: --no-kg on Port 30001..."
    SGLANG_PORT=30001 SGLANG_GPU=1 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_full_nokg" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --all --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-kg \
            --out eval/results/full_ablation_no_kg_n1315/ \
        2>&1 | tee logs/full_ablations/arm_no_kg.log

    echo "[GPU 1] Scoring --no-kg..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/full_ablation_no_kg_n1315/pipeline_*.json 2>&1 | tee logs/full_ablations/score_no_kg.log

    echo "[GPU 1] Starting Full Ablation: --no-embedding on Port 30001..."
    SGLANG_PORT=30001 SGLANG_GPU=1 SGLANG_MEM_FRACTION=0.85 SGLANG_LOG_DIR="logs/sglang_full_noembedding" \
    bash scripts/run_with_sglang.sh -- \
        venv/bin/python src/test_gorilla/test_enhanced_pipeline.py \
            --provider local --tool-schema v2_qwen \
            --all --seed 42 --split test \
            --t1-w3b-cheat-tool --phase2-reference-sql --bird-only-discovery \
            --no-embedding \
            --out eval/results/full_ablation_no_embedding_n1315/ \
        2>&1 | tee logs/full_ablations/arm_no_embedding.log

    echo "[GPU 1] Scoring --no-embedding..."
    venv/bin/python eval/scripts/bird_ex_v2.py eval/results/full_ablation_no_embedding_n1315/pipeline_*.json 2>&1 | tee logs/full_ablations/score_no_embedding.log
}

# Launch parallel workers
run_gpu0 &
PID_GPU0=$!

run_gpu1 &
PID_GPU1=$!

echo "Worker GPU 0 PID: $PID_GPU0"
echo "Worker GPU 1 PID: $PID_GPU1"

wait "$PID_GPU0"
wait "$PID_GPU1"

echo "============================================================"
echo "ALL FULL-N ABLATIONS COMPLETED AT $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"
