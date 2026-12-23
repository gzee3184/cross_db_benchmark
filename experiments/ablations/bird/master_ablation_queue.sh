#!/usr/bin/env bash
# master_ablation_queue.sh
# Master automated orchestration script to execute all paper ablations sequentially.
# Designed for unattended, robust execution on a single GPU.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT"

LOG_DIR="logs/ablation_queue_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$LOG_DIR"
MASTER_LOG="$LOG_DIR/master_queue.log"

log() {
    local msg="[$(date +'%Y-%m-%d %H:%M:%S')] $1"
    echo "$msg" | tee -a "$MASTER_LOG"
}

log "=========================================================================="
log ">>> STARTING MASTER ABLATION QUEUE"
log ">>> Project: $PROJECT_ROOT"
log ">>> Log directory: $LOG_DIR"
log "=========================================================================="

export LM_DISABLE_THINKING=1
export SGLANG_GPU=0

run_step() {
    local step_name="$1"
    local script_cmd="$2"
    local step_log="$LOG_DIR/${step_name}.log"
    
    log "--------------------------------------------------------------------------"
    log ">>> [STARTING STEP] $step_name"
    log ">>> Command: $script_cmd"
    log ">>> Log: $step_log"
    log "--------------------------------------------------------------------------"
    
    local start_time
    start_time=$(date +%s)
    
    if eval "$script_cmd" > "$step_log" 2>&1; then
        local end_time
        end_time=$(date +%s)
        local elapsed=$((end_time - start_time))
        log ">>> [SUCCESS] $step_name completed in ${elapsed}s."
    else
        local exit_code=$?
        local end_time
        end_time=$(date +%s)
        local elapsed=$((end_time - start_time))
        log ">>> [ERROR] $step_name failed with exit code $exit_code after ${elapsed}s."
        log ">>> Check log: $step_log"
    fi
}

# ==============================================================================
# STEP 1: Full N=1,315 Direct SQL Generation (No IR) Ablation
# ==============================================================================
run_step "step1_ablation_no_ir_n1315" "bash scripts/run_ablation_no_ir_n1315.sh"

# ==============================================================================
# STEP 2: Full N=1,315 Refinement Loop Gating Suite (Ungated vs No Refine)
# ==============================================================================
run_step "step2_ablation_refine_gate_n1315" "bash scripts/run_ablation_refine_gate_n1315.sh"

# ==============================================================================
# STEP 3: Offline Diagnostics & Re-Derivations
# ==============================================================================
run_step "step3_disagreement_confusion_matrix" \
    "./venv/bin/python3 eval/scripts/rederive_disagreement_gate.py .worktrees/qwen-ex-plan/eval/results/full_n1315_thinkingoff_refinegate_translatorfixed/official_scored.json"

log "=========================================================================="
log ">>> ALL ABLATION QUEUE STEPS FINISHED."
log ">>> Master log: $MASTER_LOG"
log "=========================================================================="
