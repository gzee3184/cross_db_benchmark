# Session Benchmark Runs & Results Summary

This document summarizes all experimental runs conducted, adapted, and queued during this session.

---

## 1. TEND Benchmark Runs (MongoDB NoSQL, $N=1,210$)

### A. DAIL-MQL (Completed)
* **Model**: `Qwen/Qwen3.6-27B-FP8` via SGLang on GPU 1
* **Database**: MongoDB v2 on port 27117 (`tend_v2_<db_id>`)
* **Pipeline**: Few-shot in-context learning with code-style schema representation and direct single-turn MQL aggregation generation.
* **Status**: **100% Completed** ($N=1,210 / 1,210$)
* **Key Metrics**:
  * **Execution Accuracy (EXC)**: **5.29%** (64 / 1,210 correct)
  * **Execution F1 (EXF1)**: **0.0604**
  * **Mean Latency**: **28.56s** / query (~9.6 hours total)
  * **Mean Tokens**: **2,459.9** tokens / query
* **Outcome Distribution**:
  * `value_mismatch`: 466 (38.51%)
  * `empty`: 461 (38.10%)
  * `exec_error`: 178 (14.71%)
  * `correct`: 64 (5.29%)
  * `invalid`: 21 (1.74%)
  * `gold_unscorable`: 12 (0.99%)
  * `row_subset` / `row_superset`: 8 (0.66%)
* **Artifact Paths**:
  * Final Report JSON: `cross_db_benchmark/results/tend_baselines/dail_mql/dail_mql_report.json`
  * Final Report Markdown: `cross_db_benchmark/results/tend_baselines/dail_mql/dail_mql_report.md`
  * Raw Predictions: `sota_comparison/results/dail_mql/dail_mql_predictions.jsonl`
  * Execution Log: `sota_comparison/results/dail_mql/run_dail_mql.log`

---

### B. DIN-MQL (Completed)
* **Model**: `Qwen/Qwen3.6-27B-FP8` via SGLang on GPU 1
* **Database**: MongoDB v2 on port 27117 (`tend_v2_<db_id>`)
* **Pipeline**: 4-stage decomposed in-context reasoning (Schema Linking $\to$ Complexity Classification [EASY, NON-NESTED, NESTED] $\to$ Targeted Pipeline Generation $\to$ Self-Correction & Syntax Auditor).
* **Status**: **100% Completed** ($N=1,210 / 1,210$)
* **Key Metrics**:
  * **Execution Accuracy (EXC)**: **5.21%** (63 / 1,210 correct)
  * **Execution F1 (EXF1)**: **0.0575**
  * **Mean Latency**: **39.62s** / query (~13.3 hours total)
  * **Mean Tokens**: **4,517.6** tokens / query
* **Outcome Distribution**:
  * `value_mismatch`: 475 (39.26%)
  * `empty`: 384 (31.74%)
  * `exec_error`: 227 (18.76%)
  * `correct`: 63 (5.21%)
  * `invalid`: 44 (3.64%)
  * `gold_unscorable`: 12 (0.99%)
  * `row_subset`: 4 (0.33%)
  * `row_superset`: 1 (0.08%)
* **Artifact Paths**:
  * Final Report JSON: `cross_db_benchmark/results/tend_baselines/din_mql/din_mql_report.json`
  * Final Report Markdown: `cross_db_benchmark/results/tend_baselines/din_mql/din_mql_report.md`
  * Predictions: `sota_comparison/results/din_mql/din_mql_predictions.jsonl`
  * Execution Log: `sota_comparison/results/din_mql/run_din_mql.log`
* **Auto-Teardown**: Automatically triggered upon completion of query 1,210 via `scripts/teardown_sglang_gpu1.sh`. Port 30001 closed, GPU 1 VRAM successfully released.

---

## 2. BIRD Benchmark Model Comparisons ($N=1,534$, SQLite)

Comparison of our latest CrossDB compiled pipeline across model generations:

| Model Architecture | Parameter Size / Precision | BIRD Dev EX ($N=1,534$) | Execution Crashes | Mean Latency / Query | Generational Delta |
|---|---|---:|---:|---:|---:|
| **Older: Qwen2.5-Coder** | 32B (BF16 / SGLang TP=2) | **37.81%** (580 / 1,534) | 99 (6.45%) | 39.97s | Machine 2 validation run |
| **Newer: Qwen3.6** | 27B (FP8 / Local SGLang) | **64.67%** (992 / 1,534) | 23 (1.50%) | 23.90s | **+26.86pp EX** (1.67x faster) |

* **Difficulty Breakdown (Qwen3.6 vs Qwen2.5-Coder)**:
  * Simple: **70.59%** vs 40.69% (+29.90pp)
  * Moderate: **57.11%** vs 32.33% (+24.78pp)
  * Challenging: **51.03%** vs 37.24% (+13.79pp)

---

## 3. Comprehensive Multi-Paradigm Comparison on TEND ($N=1,210$)

| System / Paradigm | Strategy Description | Total Queries (N) | Correct Queries | Execution Accuracy (EXC) | Official EXF1 | Mean Latency (s) | Mean Total Tokens | Efficiency Profile |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **DAIL-MQL** | Few-Shot In-Context Prompting + Single-Turn MQL | 1,210 | 64 | **5.29%** | 0.0604 | 28.56s | 2,460 | Direct single-turn synthesis; severe document schema mismatch |
| **DIN-MQL** | 4-Stage Decomposed Reasoning | 1,210 | 63 | **5.21%** | **0.0575** | 39.62s | 4,518 | Multi-stage decomposition; high latency, relational rules fail on MQL |
| **SQL Pivot** | NL $\to$ SQL Sketch $\to$ MQL Pipeline | 1,210 | 115 | **9.50%** | 0.0691 | 4.8s | Context cap* | Relational SQL bottleneck; 771 queries exceeded context cap during translation |
| **MAC-MQL** | Multi-Agent: Selector $\to$ Decomposer $\to$ Refiner | 1,210 | 182 | **15.04%** | 0.1650 | 78.7s | 6,765 | Heavy reasoning overhead; cascading intermediate stage errors |
| **Ours (CrossDB TEND)** | Intermediate Representation (IR) compilation to MQL | 1,210 | 390 | **32.23%** | **0.3290** | 21.7s | 7,664 | High-throughput dual-candidate compiled pipeline with execution gate |
| **SAG (Official Reference)** | Schema-as-Data Grounding with dynamic execution repair | 1,210 | 452 | **37.36%** | **0.3800** | 22.0s | 7,136 | Native NoSQL schema grounding preserving document nesting |
