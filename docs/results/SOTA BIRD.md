# Comparison with State-of-the-Art on BIRD (Qwen-27B-FP8, N=1,534)

Comparison against external SOTA systems running on the identical Qwen3.6-27B-FP8 model across all 1,534 BIRD development set questions:

| System | BIRD Dev EX ($N=1,534$) | Latency / Query | Total Benchmark Time | Total Tokens / Query | Efficiency Profile |
|---|---:|---:|---:|---:|---|
| **Ours (Qwen2.5-Coder-32B)** | **37.81%** (580 / 1,534) | 39.97s | ~17.0 hours | ~18,400 tokens | Compiled pipeline on Qwen2.5-Coder (Machine 2 validation) |
| **Claude Code Agent** (claude -p) | **47.20%** (724 / 1,534) | 59.3s | ~25.2 hours | Multi-turn (5.7 turns) | Autonomous tool agent (Bash + SQLite inspect) |
| **Ours (Qwen3.8-27B-FP8)** | **53.32%** (818 / 1,534) | 165.31s | ~70.5 hours | 6,162 tokens | Reasoning model; verbose CoT overhead (-11.35pp vs 3.6) |
| **DAIL-SQL** (ICDE'24) | **53.46%** (820 / 1,534) | 2.99s | ~1.3 hours | 1,088 tokens | Fast single-turn baseline |
| **CHESS** (EMNLP'24) | **54.43%** (835 / 1,534) | 5,595.9s (~93 min) | ~2,384.5 hours | 182,424 tokens | Multi-agent iterative testing & revision |
| **Ours (`claude-haiku-5-5`)** | **59.06%** (906 / 1,534) | 3.57s | ~1.5 hours | 698 tokens (+1,084 cache) | API compiled dual-candidate pipeline (\$5.82 total, 4 crashes) |
| **DIN-SQL** (NeurIPS'23) | **59.71%** (916 / 1,534) | 14.72s | ~6.3 hours | 1,551 tokens | Decomposed In-Context Reasoning |
| **Ours (Qwen3.6-27B-FP8)** | **64.67%** (992 / 1,534) | 23.90s | ~10.2 hours | 17,290 tokens | High-throughput compiled pipeline (Shipped reference) |
| **MAC-SQL** (COLING'24) | **64.86%** (995 / 1,534) | 30.56s | ~13.0 hours | 1,820 tokens | Multi-Agent Collaborative Refinement |
| **DeepEye-SQL** (sota fork) | **65.65%** (1,007 / 1,534) | 1,506.5s (~25 min) | ~642.0 hours | 64,264 tokens | Unbounded test-time tree search |

### Comparative Findings:
- **vs. Older Generation (Qwen2.5-Coder-32B)**: On our identical compiled pipeline, moving from Qwen2.5-Coder-32B to Qwen3.6-27B-FP8 yields **+26.86pp EX** (37.81% -> 64.67%) with a **4.3x reduction in crashes** (6.45% -> 1.50%) and **1.67x faster latency** (39.97s -> 23.90s).
- **vs. Frontier Reasoning Model (Qwen3.8-27B-FP8)**: Running our compiled pipeline on Qwen3.8 yields **53.32% EX** (818 / 1,534) at **165.31s / query**. While Qwen3.8 features extensive native chain-of-thought, this verbosity (~5,097 completion tokens/query vs ~1,850 on Qwen3.6) produces complex query variations that drift from ground-truth schema semantics, leading to an **11.35pp accuracy decline** and **6.9x latency inflation** compared to Qwen3.6.
- **vs. Closed API (`claude-haiku-5-5`)**: Running our identical compiled pipeline on `claude-haiku-5-5` achieves **59.06% EX** (906 / 1,534) with only **0.26% crashes** (4 queries) at **3.57s / query** and **\$5.82 USD** total estimated cost (\$0.0038 / query; 92.2% of queries bypassed refinement). Our local open-weight **Qwen3.6-27B-FP8** still outperforms `claude-haiku-5-5` by **+5.61pp EX** (64.67% vs. 59.06%).
- **vs. Claude Code Agent (Autonomous Terminal Agent)**:
  - Sandboxed Claude Code (`claude -p`, max-turns=15) served by Qwen3.6-27B-FP8 achieves **47.20% EX** (724 / 1,534) with mean latency **59.3s / query** and **5.7 turns**.
  - While live CLI testing virtually eliminates runtime SQL syntax crashes (**0.07%** / 1 crash), exploratory queries without index awareness induce timeouts on heavy SQLite databases (**9.19%** missing/timeout rate).
  - Our compiled pipeline outperforms Claude Code by **+17.47pp EX** (992 vs. 724 correct) at **2.5x lower latency** (23.9s vs. 59.3s).
- **vs. DIN-SQL & MAC-SQL**: When provided with verified schema DDL and proper reserved-keyword quoting matching the standards in DAIL-SQL and DeepEye-SQL forks, both pipelines demonstrate strong performance on open-weight Qwen3.6-27B-FP8 with negligible crash rates:
  - **DIN-SQL** achieves **59.71% EX** (916 / 1,534) with only **0.13% crashes** (2 queries) at **14.72s / query** and **1,551 tokens**.
  - **MAC-SQL** achieves **64.86% EX** (995 / 1,534) with only **0.39% crashes** (6 queries) at **30.56s / query** and **1,820 tokens**, virtually on par with DeepEye-SQL (64.86% vs 65.65%) while running **49x faster**.
- **vs. DAIL-SQL**: Our pipeline delivers **+11.21pp higher execution accuracy** (992 vs. 820 queries correct).
- **vs. CHESS**: Our pipeline delivers **+10.24pp higher execution accuracy** (992 vs. 835 queries correct) at **234.1x lower latency** and **10.6x fewer tokens**.
- **vs. DeepEye-SQL**: Ours reaches **98.5% of SOTA accuracy** (64.67% vs. 65.65%, a 0.98pp gap / 15 queries) at **63.0x lower latency** and **3.7x fewer tokens**.
