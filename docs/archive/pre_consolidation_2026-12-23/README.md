# Benchmark Execution Logs, Prediction Archive, and Model Evaluations

**Models Evaluated**:
1. `Qwen/Qwen3.6-27B-FP8` (Canonical compiled reference baseline and ablations)
2. `Qwen/Qwen2.5-Coder-32B-Instruct` (Cross-model validation run on 2x RTX A6000 with TP=2)

**Host Hardware & Serving**:
* 3x NVIDIA RTX A6000 (48GB VRAM each = 144GB total VRAM)
* Linux x86_64, SGLang v0.5.19, CUDA 13.2, PyTorch 2.13.0+cu130
* Date of Collection: September – October 2026

**Benchmarks Covered**:
1. **TEND (MongoDB / Document Store)**: 1,210 natural language questions across 11 MongoDB databases.
2. **BIRD (SQLite / Relational)**: 1,534 natural language questions across 11 SQLite databases (official dev split).

---

## Directory Tree Overview

```
.
├── README.md                      # This document (field definitions, file catalog, model comparisons)
├── RESULTS.md                     # Canonical summary results and ablation comparison tables
├── tend_baselines/                # Full per-query predictions and evaluations for TEND (N=1,210)
│   ├── sag_qwen27b/               # Schema-as-Data Grounding (37.36% EXC, 1,210 records)
│   ├── sql_pivot_qwen27b/         # SQL Sketch -> MQL Pipeline (9.50% EXC, 1,210 records)
│   └── mac_mql_qwen27b/           # Multi-Agent Collaborative MQL (15.04% EXC, 1,210 queries)
├── bird_ablations/                # Architectural ablations on BIRD Dev set (N=1,534)
│   ├── ablation_no_values_multi_hop_lexical/ # Compound Knockout partial run (421 queries)
│   ├── ablation_no_adaptive/      # No adaptive search depth (54.37% EX, 1,534 queries)
│   ├── ablation_no_embedding/     # No dense semantic embeddings (45.57% EX, 1,534 queries)
│   ├── ablation_no_ir/            # Direct SQL without IR (50.33% EX, 1,534 queries)
│   ├── ablation_no_lexical/       # No lexical overlap matching (47.26% EX, 1,534 queries)
│   ├── ablation_no_multi_hop/     # No multi-hop graph expansion (46.48% EX, 1,534 queries)
│   ├── ablation_no_refine/        # No iterative refinement loop (46.81% EX, 1,534 queries)
│   ├── ablation_single_candidate/ # Single candidate without dual arbitration (46.94% EX)
│   ├── ablation_no_rerank/        # Local partial run (queries 1-950)
│   └── ablation_ungated/          # Offloaded marker (ran on remote Blackwell GPU)
├── bird_external_baselines/       # External SOTA BIRD runs on Qwen-27B-FP8 (N=1,534)
│   ├── din_sql_qwen/              # DIN-SQL baseline (59.71% EX, 916 correct)
│   ├── mac_sql_qwen/              # MAC-SQL baseline (64.86% EX, 995 correct)
│   └── deepeye_sql_qwen/          # DeepEye-SQL baseline (65.65% EX, 1,007 correct)
├── bird_model_evaluations/        # Multi-model evaluation sweeps on full BIRD Dev set (N=1,534)
│   ├── qwen25_coder32b_n1534/     # Qwen2.5-Coder-32B full run (37.81% EX, 580 correct)
│   └── smoke_test_qwen25_coder32b/ # Pre-flight 10-query validation run
├── runner_scripts/                # Server launcher and benchmark execution shell scripts
│   ├── launch_qwen25_coder32b.sh  # SGLang TP=2 launcher script (GPUs 0,1, port 30000)
│   ├── run_bird_qwen25_coder32b.sh # Full automated evaluation pipeline script
│   ├── start_sglang_server.sh     # General SGLang server startup script
│   ├── stop_sglang_server.sh      # Graceful shutdown helper for SGLang servers by port
│   ├── run_fresh_sag_gpu1.sh      # SAG baseline runner script on GPU 1
│   ├── run_sql_pivot_gpu1.sh      # SQL Pivot baseline runner script on GPU 1
│   ├── run_full_mac_mql_gpu0.sh   # MAC-MQL full evaluation script on GPU 0
│   ├── run_compound_knockout_gpu1.sh # Compound knockout ablation runner
│   └── run_single_candidate_gpu0.sh  # Single candidate ablation runner
└── execution_logs/                # Raw console stdout/stderr logs from background runs and queues
```

---

## 1. Model Architecture Cross-Comparison on BIRD ($N=1,534$)

Comparison between open-weight model architectures evaluated on the identical compiled multi-candidate CrossDB pipeline across all 1,534 questions of the official BIRD development set:

| Model Architecture | Dev EX ($N=1,534$) | Correct Queries | Crashes | Crash Rate | Mean Latency | Wall-Clock Time | Hardware / Serving |
|---|---:|---:|---:|---:|---:|---|---|
| **Qwen3.6-27B-FP8** (Shipped Reference) | **64.67%** | 992 / 1,534 | 23 | 1.50% | 23.90s | ~10.2 hours | 1x A6000 (SGLang FP8) |
| **Qwen2.5-Coder-32B-Instruct** | **37.81%** | 580 / 1,534 | 99 | 6.45% | 39.97s | 2h 08m | 2x A6000 (SGLang TP=2) |

### Key Architectural Findings:
1. **Accuracy Differential (+26.86pp)**: `Qwen3.6-27B` outperforms `Qwen2.5-Coder-32B` by +26.86 percentage points on the identical pipeline and dev set, showing substantially stronger schema-grounding and tool-arbitration performance.
2. **Crash Rate Reduction (4.3x)**: `Qwen3.6-27B` exhibits a 4.3x lower crash rate (1.50% vs. 6.45%), correctly generating SQLite reserved-keyword quoting and escaping column identifiers containing spaces or symbols (e.g. `` `FRPM Count (K-12)` ``).
3. **Throughput Scaling**: Serving `Qwen2.5-Coder-32B` across 2x A6000 with Tensor Parallelism (`--tp 2`) delivered high aggregate memory bandwidth, processing all 1,534 queries in **2 hours and 8 minutes** with 8 parallel worker threads.

---

## 2. Details of `bird_model_evaluations/`

### A. `qwen25_coder32b_n1534/`
* **Run Start**: `2026-10-15T10:53:19Z`
* **Run Completion**: `2026-10-15T13:01:52Z` (Duration: 2h 08m 33s)
* **Serving**: SGLang v0.5.19 on `http://localhost:30000/v1` with `--tp-size 2`, `--mem-fraction-static 0.90`, `--context-length 16384`, `--tool-call-parser qwen`.
* **Files**:
  * `summary.json`: High-level metrics (`total_queries: 1534`, `correct_queries: 580`, `execution_accuracy: 37.81`, `execution_crashes: 99`, `crash_rate: 6.45`, `mean_latency_s: 39.97`).
  * `results.json`: Complete 1,534-element JSON array containing every prediction, gold SQL, predicted SQL, branch used, and latency.
  * `results_partial.jsonl`: Incremental real-time checkpoint stream log.

### B. `smoke_test_qwen25_coder32b/`
* **Status**: 10-query pre-flight validation run completed successfully with 0 fatal crashes before initiating the full benchmark.
* **Files**: `summary.json`, `results.json`, `results_partial.jsonl`.

---

## 3. TEND Baselines (`tend_baselines/`)

TEND evaluates text-to-MQL conversion on 1,210 queries across 11 MongoDB databases.

### A. `sag_qwen27b/` (Schema-as-Data Reference Solver)
* **Status**: Complete evaluation across all 1,210 queries.
* **Accuracy**: **37.36% EXC** (`0.373554`), **0.378877 EXF1**.
* **Key Files**:
  * `solver_predictions.jsonl`: 1,146 successfully predicted queries with full generated MQL pipelines, query metadata, and latency.
  * `solver_failures.jsonl`: 64 failure records (anomalies / timeouts).
  * `evaluation/per_record_metrics.jsonl` & `.csv`: Record-level execution accuracy, set-equality matching, outcome decomposition (`correct`, `value_mismatch`, `empty`, `exec_error`), and latency.
  * `evaluation/report.json` & `.md`: Formal evaluation summary.
  * `run_summary.json`: High-level run telemetry, token counts (16.3M prompt tokens, 18.4M completion tokens), and error counts.
  * `run.log`, `progress.jsonl`, `cost_summary.jsonl`: Full step-by-step progress and LLM invocation logs.

### B. `sql_pivot_qwen27b/` (SQL Pivot Baseline)
* **Status**: Complete evaluation across all 1,210 queries.
* **Accuracy**: **9.50% EXC** (`0.095041`), **0.069083 EXF1**.
* **Key Findings**: 429 queries produced valid predictions; 771 failed due to context length overflow (`context_overflow`) on complex document schemas when synthesizing multi-stage relational joins.
* **Key Files**:
  * `baseline_predictions.jsonl`: 429 generated MQL predictions.
  * `baseline_failures.jsonl`: Detailed error dumps and prompt contexts for all 781 failures.
  * `evaluation/per_record_metrics.jsonl` & `.csv`: Detailed per-record breakdown for all 1,210 questions.
  * `evaluation/report.json` & `.md`: Headline metrics and outcome breakdown.
  * `run_summary.json`: Token counts, wall-clock timing, and failure classification.

### C. `mac_mql_qwen27b/` (Multi-Agent Modular MQL)
* **Status**: Complete evaluation across all 1,210 queries.
* **Accuracy**: **15.04% EXC** (182 / 1,210 correct), **2.89% Strict EVM**, **0.0323 EXF1**.
* **Key Files**:
  * `per_query_details.jsonl`: Complete 1,210-line per-query dataset. Each JSON line contains: `question_id`, `db_id`, `predicted_mql`, `gold_mql`, `correct` (bool), `refine_attempts`, `tokens`, and `latency`.
  * `eval_report.json`: Aggregate metrics, mean latency (78.74s), token usage (6,764.9 tokens/query), and refinement breakdown (663 clean 0-refine executions, 52 repaired on round 1, 495 repaired on round 2).
  * `mac_mql_full_gpu0.log`: Console execution trace.

---

## 4. BIRD Dev Set Ablations (`bird_ablations/`)

All ablations test the impact of isolating specific components in the multi-candidate compiled cross-database engine on the official BIRD development set ($N=1,534$).

### File Schema in Each Ablation Folder
* `results.json`: Complete JSON array of all 1,534 queries.
* `results_partial.jsonl`: Line-by-line streaming checkpoint generated during execution.
* `summary.json`: Evaluated count, correct queries, execution accuracy, crash rate, and ablation flags.

### Special Ablation Notes
1. **Compound Knockout (`ablation_no_values_multi_hop_lexical/`)**:
   * **Status**: Partial run cancelled after 421 queries to free GPU compute.
   * Contains `results_partial.jsonl` with 421 complete query evaluations and `compound_knockout_gpu1.log`.
2. **Ungated Refinement (`ablation_ungated/`)**:
   * **Status**: Offloaded to a remote Blackwell RTX 6000 GPU cluster.
   * Contains `DEQUEUED` file documenting timestamp and remote offload rationale.
3. **Machine 2 Offloaded Arms (`--no-values` & `--no-kg`)**:
   * Evaluated on Machine 2 (2x RTX A6000): `--no-values` achieved 52.77% EX (809/1,533) and `--no-kg` achieved 51.34% EX (787/1,533). Summary numbers are tabulated in `RESULTS.md`.

---

## 5. External SOTA Baselines on Qwen-27B-FP8 (`bird_external_baselines/`)

Evaluated on the exact same BIRD development benchmark ($N=1,534$) under identical SGLang inference settings:

* **DIN-SQL (`din_sql_qwen/`)**: 59.71% EX (916 / 1,534), 2 crashes (0.13%), 14.72s/query, 1,551 tokens/query.
* **MAC-SQL (`mac_sql_qwen/`)**: 64.86% EX (995 / 1,534), 6 crashes (0.39%), 30.56s/query, 1,820 tokens/query.
* **DeepEye-SQL (`deepeye_sql_qwen/`)**: 65.65% EX (1,007 / 1,534), 1,506s/query, 64,264 tokens/query.

---

## 6. Execution Logs (`execution_logs/`)

Contains raw background process output logs documenting exact launch flags, timestamped milestones, and progress tickers:
* `bird_qwen25_coder32b_n1534.log`: Full BIRD evaluation log for Qwen2.5-Coder-32B.
* `bird_qwen25_coder32b_runner.log`: Overall pipeline execution and polling log.
* `smoke_test_qwen25_coder32b.log`: Smoke test execution log.
* `sglang_qwen25_coder32b_30000.log`: SGLang server stdout/stderr with TP=2 initialization traces.
* `bird_ablations_gpu0.log`, `bird_ablations_gpu1.log`, `bird_ablations_gpu2.log`: GPU queue logs for ablations.
* `single_candidate_gpu0.log`: Single candidate baseline evaluation log.
* `compound_knockout_gpu1.log`: Compound knockout ablation run log.
* `sql_pivot_gpu1.log`: SQL Pivot baseline execution on GPU 1.
* `tend_sag_full_gpu1.log`: Official SAG reference solver evaluation on GPU 1.

---

## 7. Runner Scripts & Replication (`runner_scripts/`)

All scripts include sensible defaults and GPU pinning:

* **`launch_qwen25_coder32b.sh`**:
  Launches SGLang server hosting `Qwen/Qwen2.5-Coder-32B-Instruct` with Tensor Parallelism 2 (`--tp-size 2`) across `CUDA_VISIBLE_DEVICES=0,1` on port 30000. Includes automatic health check polling against `http://127.0.0.1:30000/health`.
* **`run_bird_qwen25_coder32b.sh`**:
  Executes the pre-flight smoke test followed by the full 1,534-query BIRD development set evaluation using 8 parallel worker threads, directing output to `results/bird_qwen25_coder32b_n1534/`. Automatically invokes `stop_sglang_server.sh` upon completion to release VRAM.
* **`start_sglang_server.sh`**:
  Generic launcher wrapper for single-GPU or multi-GPU SGLang instances, supporting configurable model paths, ports, and GPU IDs.
* **`stop_sglang_server.sh <port>`**:
  Cleanly terminates all process tree instances (including PyTorch Inductor child workers) associated with the specified port (e.g. `scripts/stop_sglang_server.sh 30000`).
* **`run_fresh_sag_gpu1.sh`**:
  Runs Schema-as-Data (SAG) baseline evaluation on TEND (MongoDB) on GPU 1.
* **`run_sql_pivot_gpu1.sh`**:
  Runs SQL Pivot baseline on TEND (MongoDB) on GPU 1.
* **`run_full_mac_mql_gpu0.sh`**:
  Runs MAC-MQL full evaluation on TEND (MongoDB) on GPU 0.
* **`run_compound_knockout_gpu1.sh`** & **`run_single_candidate_gpu0.sh`**:
  Runs the compound knockout and single candidate ablations on BIRD.

