# BIRD Analysis

## 1. Full BIRD Dev Set Stratification and Accuracy Funnel ($N=1,534$)

### 1.1 Performance by Query Difficulty
Evaluated on the full official BIRD 2024-06-27 development set:

| Difficulty Class | BIRD Dev EX ($N=1,534$) | Latency / Query | Total Tokens / Query |
|---|---:|---:|---:|
| **Simple** | **70.59%** (653 / 925) | 20.3s | 17,251 |
| **Moderate** | **57.11%** (265 / 464) | 28.3s | 17,437 |
| **Challenging** | **51.03%** (74 / 145) | 32.5s | 17,070 |
| **Overall Dev Set** | **64.67%** (992 / 1,534) | **23.9s** | **17,290** |

### 1.2 Pipeline Accuracy Funnel
Query retention rate across each sequential module of the relational engine:

| Funnel Stage | Retention Rate | Failure Mode |
|---|---:|---|
| **1. Input Questions** | 100.00% (1,534 / 1,534) | Initial natural language questions and evidence hints |
| **2. Schema Discovery** | 74.90% (1,149 / 1,534) | Missing required tables in candidate universe (385 queries) |
| **3. Valid IR Compilation** | 100.00% (1,534 / 1,534) | JSON IR syntax or translation failure (0 queries) |
| **4. Live SQLite Execution** | 98.50% (1,511 / 1,534) | Runtime database execution exceptions (23 queries) |
| **5. Refinement Gate Bypass** | 100.00% (1,534 / 1,534) | Queries passing error and shape verification gates |
| **6. Official Set-Equality EX** | **64.67%** (992 / 1,534) | Scored correct against ground truth database results |

---

## 2. Autonomous Agent Evaluation: Claude Code on BIRD ($N=1,534$)

Full development benchmark evaluated using headless sandboxed Claude Code (`claude -p`, max 15 turns) served by `Qwen/Qwen3.6-27B-FP8` via SGLang + Anthropic adapter. The agent had access to bash tools to run `sqlite3` CLI commands directly on dev databases.

### 2.1 Performance by Database

| Database | Claude Code EX | Latency / Query | Mean Turns |
|---|---:|---:|---:|
| `california_schools` | **43.82%** (39 / 89) | 88.0s | 6.0 |
| `card_games` | **36.65%** (70 / 191) | 57.4s | 6.3 |
| `codebase_community` | **53.76%** (100 / 186) | 42.7s | 5.5 |
| `debit_card_specializing` | **48.44%** (31 / 64) | 57.5s | 6.4 |
| `european_football_2` | **55.04%** (71 / 129) | 53.8s | 5.2 |
| `financial` | **44.34%** (47 / 106) | 94.9s | 5.1 |
| `formula_1` | **43.68%** (76 / 174) | 47.6s | 5.2 |
| `student_club` | **55.70%** (88 / 158) | 42.2s | 5.5 |
| `superhero` | **74.42%** (96 / 129) | 27.6s | 4.7 |
| `thrombosis_prediction` | **17.79%** (29 / 163) | 106.9s | 6.1 |
| `toxicology` | **53.10%** (77 / 145) | 52.6s | 6.6 |
| **Overall Benchmark Total** | **47.20%** (724 / 1,534) | **59.3s** | **5.7** |

### 2.2 Performance by Query Difficulty

| Difficulty Class | Claude Code EX | Shipped Pipeline EX | Delta vs. Ours |
|---|---:|---:|---:|
| **Simple** | **51.30%** (474 / 924) | **70.59%** (653 / 925) | -19.29pp |
| **Moderate** | **42.03%** (195 / 464) | **57.11%** (265 / 464) | -15.08pp |
| **Challenging** | **37.93%** (55 / 145) | **51.03%** (74 / 145) | -13.10pp |
| **Overall Dev Set** | **47.20%** (724 / 1,534) | **64.67%** (992 / 1,534) | **-17.47pp** |

### 2.3 Failure & Error Profile
- **Clean Execution / Verification Rate**: Claude Code's interactive tool loop verifies SQL execution before returning, achieving a **99.93% syntax validity rate** (only 1 runtime syntax crash / 0.07%).
- **Timeouts / Missing Predictions**: 141 queries (9.19%) exceeded execution limits or turn caps (primarily on large databases such as `financial` and `thrombosis_prediction` where exploratory queries without indexed filters stalled).
- **Latency & Turn Overhead**: Average latency was **59.3s** per query with **5.7 interactive tool turns**, compared to **23.9s** for the single-pass compiled pipeline.

### 2.4 CHESS Benchmark Subset Comparison ($N=1,315$)
Evaluating Claude Code across the exact 1,315-query subset defined by the CHESS benchmark (`sota_comparison/chess/bird_test_chess.json`):
- **Claude Code Agent EX**: **47.22%** (621 / 1,315)
- **Timeouts / Missing SQL**: 129 queries (9.81%)
- **Runtime Syntax Crashes**: 0 (0.00%)
- **Mean Latency**: 60.3s / query
- **Mean Interactive Turns**: 5.7 turns
- **Comparative Context**: While the full multi-agent CHESS framework achieves **54.43% EX** (835 / 1,534), it requires **5,595.9s (~93 minutes)** and **182,424 tokens** per query. Sandboxed Claude Code delivers 86.8% of CHESS's accuracy at **92.8x lower latency** (60.3s vs. 5,595.9s). Our compiled pipeline outperforms both systems (**64.67% EX** on BIRD) at **23.90s** per query.

---

## 3. Backbone Model Comparison: Older vs. Newer Qwen on Our Pipeline ($N=1,534$)

Comparison of our latest compiled pipeline running across two generations of open-weight models evaluated on the official BIRD development set ($N=1,534$):
- **Older Model**: `Qwen/Qwen2.5-Coder-32B-Instruct` (served with TP=2 on 2x RTX A6000)
- **Newer Model**: `Qwen/Qwen3.6-27B-FP8` (served locally on RTX PRO 6000 Blackwell)

### 3.1 Overall & Difficulty Breakdown

| Difficulty Class | Qwen2.5-Coder-32B EX | Qwen3.6-27B-FP8 EX | Generational Delta |
|---|---:|---:|---:|
| **Simple** | 40.69% (376 / 924) | **70.59%** (653 / 925) | **+29.90pp** |
| **Moderate** | 32.33% (150 / 464) | **57.11%** (265 / 464) | **+24.78pp** |
| **Challenging** | 37.24% (54 / 145) | **51.03%** (74 / 145) | **+13.79pp** |
| **Overall Dev Set** | **37.81%** (580 / 1,534) | **64.67%** (992 / 1,534) | **+26.86pp** |
| **Execution Crashes** | 99 (6.45%) | **23 (1.50%)** | **-4.95pp crashes** |
| **Latency / Query** | 39.97s | **23.90s** | **1.67x faster** |

### 3.2 Performance by Database

| Database | Qwen2.5-Coder-32B EX | Qwen3.6-27B-FP8 EX | Delta EX | Qwen2.5-Coder Latency | Qwen3.6 Latency |
|---|---:|---:|---:|---:|---:|
| `california_schools` | 23.60% (21 / 89) | **64.04%** (57 / 89) | +40.44pp | 41.9s | 24.3s |
| `card_games` | 29.32% (56 / 191) | **63.35%** (121 / 191) | +34.03pp | 36.3s | 18.2s |
| `codebase_community` | 44.09% (82 / 186) | **69.35%** (129 / 186) | +25.26pp | 34.3s | 21.0s |
| `debit_card_specializing` | 32.81% (21 / 64) | **56.25%** (36 / 64) | +23.44pp | 48.6s | 23.1s |
| `european_football_2` | 44.96% (58 / 129) | **68.22%** (88 / 129) | +23.26pp | 40.4s | 24.8s |
| `financial` | 28.30% (30 / 106) | **57.55%** (61 / 106) | +29.25pp | 44.1s | 31.5s |
| `formula_1` | 35.06% (61 / 174) | **64.37%** (112 / 174) | +29.31pp | 42.5s | 25.1s |
| `student_club` | 45.57% (72 / 158) | **73.42%** (116 / 158) | +27.85pp | 38.7s | 20.4s |
| `superhero` | 54.26% (70 / 129) | **79.84%** (103 / 129) | +25.58pp | 34.6s | 19.8s |
| `thrombosis_prediction` | 34.36% (56 / 163) | **50.31%** (82 / 163) | +15.95pp | 40.8s | 33.2s |
| `toxicology` | 36.55% (53 / 145) | **60.00%** (87 / 145) | +23.45pp | 45.9s | 25.6s |
| **Overall Dev Set** | **37.81%** (580 / 1,534) | **64.67%** (992 / 1,534) | **+26.86pp** | **39.97s** | **23.90s** |

---

## 4. Frontier Generational Evaluation: Qwen 3.8 27B FP8 on BIRD ($N=1,534$)

Full development benchmark evaluated on the frontier open-weight reasoning model `Qwen/Qwen3.8-27B-FP8` served by local SGLang on GPU 0.

### 4.1 Overall Performance & Difficulty Stratification

| Difficulty Class | Evaluated (N) | Correct | Execution Accuracy (EX) | Mean Latency (s) | Qwen3.6-27B EX | Delta vs Qwen3.6 |
|---|---:|---:|---:|---:|---:|---:|
| **Simple** | 925 | 550 | **59.46%** | 155.34s | 70.59% | -11.13pp |
| **Moderate** | 464 | 206 | **44.40%** | 173.55s | 57.11% | -12.71pp |
| **Challenging** | 145 | 62 | **42.76%** | 202.55s | 51.03% | -8.27pp |
| **Overall Dev Set** | **1,534** | **818** | **53.32%** | **165.31s** | **64.67%** | **-11.35pp** |

### 4.2 Performance by Database

| Database | Evaluated (N) | Correct | Execution Accuracy (EX) | Mean Latency (s) | Qwen3.6-27B EX | Delta vs Qwen3.6 |
|---|---:|---:|---:|---:|---:|---:|
| `california_schools` | 89 | 45 | **50.56%** | 157.72s | 64.04% | -13.48pp |
| `card_games` | 191 | 84 | **43.98%** | 160.42s | 63.35% | -19.37pp |
| `codebase_community` | 186 | 104 | **55.91%** | 161.94s | 69.35% | -13.44pp |
| `debit_card_specializing` | 64 | 33 | **51.56%** | 161.20s | 56.25% | -4.69pp |
| `european_football_2` | 129 | 76 | **58.91%** | 173.13s | 68.22% | -9.31pp |
| `financial` | 106 | 48 | **45.28%** | 209.65s | 57.55% | -12.27pp |
| `formula_1` | 174 | 68 | **39.08%** | 165.95s | 64.37% | -25.29pp |
| `student_club` | 158 | 104 | **65.82%** | 149.21s | 73.42% | -7.60pp |
| `superhero` | 129 | 90 | **69.77%** | 136.92s | 79.84% | -10.07pp |
| `thrombosis_prediction` | 163 | 87 | **53.37%** | 172.28s | 50.31% | +3.06pp |
| `toxicology` | 145 | 79 | **54.48%** | 177.41s | 60.00% | -5.52pp |
| **Overall Benchmark Total** | **1,534** | **818** | **53.32%** | **165.31s** | **64.67%** | **-11.35pp** |

### 4.3 Efficiency & Reasoning Token Expenditure
- **Execution Crashes**: 57 queries (3.72%), compared to 23 (1.50%) on Qwen3.6 and 99 (6.45%) on Qwen2.5-Coder.
- **LLM Invocations**: 4,419 calls.
- **Token Usage**: 1,633,830 input tokens, 7,818,431 output tokens (mean 5,097 output tokens/query).
- **Latency Inflation**: 165.31s / query (mean benchmark runtime ~70.5 hours), a 6.9x latency expansion compared to Qwen3.6 (23.90s / query).
- **Analysis**: Qwen3.8's test-time reasoning loops produce lengthy internal reflections. While helpful in general code synthesis, Text-to-SQL requires exact column projection and join cardinality alignment. The extended output tokens introduced over-complicated WHERE conditions and unneeded nested subqueries that failed strict set-equality execution checks.

