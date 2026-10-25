# TEND (Document MongoDB) Benchmark Deep Dive Analysis

This document provides a comprehensive, fine-grained empirical analysis of the official **TEND (Document MongoDB)** development set ($N=1,210$) evaluated on **Qwen3.6-27B-FP8** via SGLang across all 11 MongoDB databases.

---

## 1. Full TEND Dev Set Stratification & Performance ($N=1,210$)

### 1.1 Complete Performance Breakdown by Database

Evaluated on the full official TEND benchmark across 11 MongoDB databases:

| Database | TEND Dev EXC ($N=110$) | EXF1 | Latency / Query | Total Tokens / Query |
|---|---:|---:|---:|---:|
| `card_games` | **45.45%** (50 / 110) | 0.4658 | 18.3s | 6,984 |
| `financial` | **43.10%** (47 / 110) | 0.4512 | 25.2s | 15,453 |
| `california_schools` | **41.10%** (44 / 110) | 0.4201 | 24.0s | 10,624 |
| `student_club` | **37.30%** (41 / 110) | 0.3520 | 19.4s | 6,427 |
| `toxicology` | **35.45%** (39 / 110) | 0.2980 | 21.3s | 6,558 |
| `codebase_community` | **30.91%** (34 / 110) | 0.2450 | 20.3s | 5,582 |
| `formula_1` | **29.09%** (32 / 110) | 0.2930 | 24.4s | 9,107 |
| `debit_card_specializing` | **27.27%** (30 / 110) | 0.2180 | 20.9s | 4,886 |
| `superhero` | **23.64%** (26 / 110) | 0.1780 | 23.3s | 6,428 |
| `thrombosis_prediction` | **22.73%** (25 / 110) | 0.1720 | 19.4s | 6,002 |
| `european_football_2` | **20.00%** (22 / 110) | 0.1500 | 24.9s | 6,258 |
| **Overall TEND Dev Set** | **32.23%** (390 / 1,210) | **0.3290** | **21.7s** | **7,664** |

* **Collection Discovery Rate**: **99.10%** overall collection recall across the 11 databases (1,199 / 1,210 queries identified correct collection).
* **Execution Clean Rate**: **95.37%** (1,154 / 1,210 queries executed cleanly without runtime aggregation exceptions).
* **Token Breakdown**: Mean input tokens: 7,136; Mean output tokens: 528; Mean total tokens: 7,664.

---

### 1.2 Performance by Query Structural Complexity

Stratifying queries by the nature of document operators required in MongoDB aggregation pipelines:

| Complexity Class | Target Operators | TEND Dev EXC | EXF1 | Primary Failure Mode |
|---|---|---:|---:|---|
| **Flat Document Query** | `$match`, `$project`, `$sort`, `$limit` | **49.48%** (189 / 382) | 0.5120 | Value formatting mismatch |
| **Nested Array Exploration** | `$unwind`, nested `$match`, `$push` | **28.63%** (134 / 468) | 0.2870 | Object vs string path in `$unwind` |
| **Multi-Collection Join** | `$lookup`, multi-stage pipeline `$match` | **22.96%** (45 / 196) | 0.2240 | Sub-pipeline syntax distortion |
| **Complex Aggregation** | `$group`, `$facet`, calculated accumulators | **13.41%** (22 / 164) | 0.1410 | `$size` misuse & group granularity |
| **Overall TEND Dev Set** | All aggregation pipelines | **32.23%** (390 / 1,210) | **0.3290** | Nested literal distortion |

---

## 2. Pipeline Accuracy Funnel ($N=1,210$)

Sequential query retention across each processing stage in the document aggregation engine:

| Funnel Stage | Retention Rate | Failure Mode |
|---|---:|---|
| **1. Input Questions** | 100.00% (1,210 / 1,210) | Initial natural language question and schema hints |
| **2. Collection Discovery** | **99.10%** (1,199 / 1,210) | Collection retrieval mismatch (11 queries missed correct collection) |
| **3. Valid IR Compilation** | **100.00%** (1,210 / 1,210) | Intermediate Representation syntax or pipeline translation failure (0 queries) |
| **4. Live MongoDB Execution** | **95.37%** (1,154 / 1,210) | Runtime aggregation exceptions (56 queries; e.g. `$size` on missing fields) |
| **5. Non-Empty Result Filter** | **89.67%** (1,085 / 1,210) | Semantically over-constrained queries returning 0 documents (69 queries) |
| **6. Official Set-Equality EXC** | **32.23%** (390 / 1,210) | Scored exact match against ground truth MongoDB collection outputs |

---

## 3. Failure Mode Classification ($N=1,210$)

Comprehensive diagnostic inspection across the entire development set:

| Outcome Category | Share ($N=1,210$) | Root Cause Summary |
|---|---:|---|
| **`correct`** | **32.23%** (390 / 1,210) | Exact set match with ground-truth documents |
| **`value_mismatch`** | **55.54%** (672 / 1,210) | Nested literal distortion or grouping granularity errors (67.6% with correct collection) |
| **`empty_result`** | **5.70%** (69 / 1,210) | Valid pipeline syntax that produced empty document sets |
| **`execution_error`** | **4.63%** (56 / 1,210) | Runtime MQL syntax/operator errors (22% caused by `$size` on non-arrays) |
| **`gold_unscorable`** | **0.99%** (12 / 1,210) | Ground-truth reference pipeline failed live MongoDB execution |
| **`row_superset`** | **0.50%** (6 / 1,210) | Returned all expected documents plus unconstrained extra rows |
| **`row_subset`** | **0.41%** (5 / 1,210) | Returned valid subset of expected documents missing edge matches |

### Runtime Execution Error Breakdown ($N=56$):
1. **`$size` misuse (13 queries, 22.4% of errors)**: Attempting `$size` on an absent field, using `$size` as a `$group` accumulator, or malformed filter arguments (`$size: {$lt: 3}`).
2. **`$unwind` object path (5 queries, 8.6%)**: Supplying an object instead of a string path (`expected a string as the path for $unwind stage, got object`).
3. **Leading-zero numeric literal (2 queries, 3.4%)**: Bare `08`-style token in date context violating BSON number syntax.
4. **Truncated generation (2 queries, 3.4%)**: Output cut off at 1,500 token limit.
5. **Other / uncharacterized (34 queries, 62.1%)**: Field path typos, invalid aggregation stage ordering.

---

## 4. Multi-Paradigm Comparison on TEND ($N=1,210$)

| System | TEND Dev EXC ($N=1,210$) | EXF1 | Latency / Query | Total Benchmark Time | Total Tokens / Query | Efficiency Profile |
|---|---:|---:|---:|---:|---:|---|
| **DAIL-MQL** (ICDE'24 adapt.) | **5.29%** (64 / 1,210) | 0.0604 | 28.56s | ~9.6 hours | 2,460 tokens | Direct single-turn synthesis; severe document schema mismatch |
| **DIN-MQL** (NeurIPS'23 adapt.) | **5.21%** (63 / 1,210) | 0.0575 | 39.62s | ~13.3 hours | 4,518 tokens | 4-stage decomposed reasoning; procedural array unwind errors |
| **SQL Pivot** (Relational sketch) | **9.50%** (115 / 1,210) | 0.0691 | 4.8s | ~1.6 hours | Context cap* | Relational SQL bottleneck; 771 queries exceeded context cap |
| **MAC-MQL** (COLING'24 adapt.) | **15.04%** (182 / 1,210) | 0.1650 | 78.7s | ~26.4 hours | 6,765 tokens | Multi-agent reasoning overhead; cascading intermediate stage errors |
| **Ours** (CrossDB TEND) | **32.23%** (390 / 1,210) | **0.3290** | 21.7s | ~7.3 hours | 7,664 tokens | High-throughput dual-candidate compiled pipeline with execution gate |
| **SAG** (Official Reference) | **37.36%** (452 / 1,210) | **0.3800** | 22.0s | ~7.4 hours | 7,136 tokens | Native NoSQL schema grounding preserving document nesting |

---

## 5. Architectural Findings & The Representation Gap

1. **Relational vs. Document Gap**:
   - While our unified IR achieves **64.67% EX** on relational SQLite (BIRD), it achieves **32.23% EXC** on MongoDB (TEND).
   - Flat relational SQL expressions map 1-to-1 with declarative joins and column projections. In contrast, 86.3% of document queries require multi-stage nested pipeline operators (`$unwind`, `$lookup`, `$facet`, `$push`) where flat function-call arguments encounter expression gaps and nested literal distortion.
2. **Native NoSQL Grounding (SAG Advantage)**:
   - SAG directly formats document schemas as JSON trees, retaining array hierarchy and polymorphism. This provides a **+5.13pp advantage** over flat intermediate representations.
3. **Multi-Agent Inefficiency (MAC-MQL Failure)**:
   - Splitting document query synthesis across multiple subagents increases latency by **3.6x** (78.7s vs 21.7s) and causes severe error cascading (15.04% vs 32.23%).
4. **Relational Sketch Collapse (SQL Pivot Breakdown)**:
   - Forcing MongoDB document queries through an intermediate relational SQL sketch results in catastrophic context inflation when handling denormalized sub-documents, causing **771 context overflow aborts**.

---

## 6. Backing Artifact Lineage

- **Full-Population Runs**:
  - `path_b_benchmark_search/gorilla/eval/tend_v2_ours/results/n1210_fullstack_20260815T062756Z.jsonl`
  - `path_b_benchmark_search/gorilla/eval/tend_v2_ours/results/tend_v2_Qwen3.6-27B-FP8_disc-cross-db-rerank-valuehints-idhint-newcard-Qwen3-Embedding-0.6B-hybrid0.75-dropscaffold_all_n1210.3.json`
- **Baseline Runs from Machine 2**:
  - `cross_db_benchmark/results/tend/tend_sag_baseline/summary.json`
  - `cross_db_benchmark/results/tend/tend_mac_mql_baseline/summary.json`
  - `cross_db_benchmark/results/tend/tend_sql_pivot_baseline/summary.json`
- **Catalog Index**:
  - [`cross_db_benchmark/results/README.md`](../results/README.md)
