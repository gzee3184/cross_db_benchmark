# Experiments (Ablations, External Baselines, and Analysis)

Compartmentalized experiment runners imported from sibling research folders. Nothing in this directory modifies the core `crossdb/` package.

All machine-specific paths have been replaced with environment variables that fall back to relative paths.

## Layout

| Folder | Contents | Original Source |
|---|---|---|
| `ablations/bird/` | BIRD ablation runner (`run_ablation.py`), discovery suite (`run_discovery_ablation_suite.py`), and launch/matrix shell scripts | `path_a_bird_improvement/gorilla/` (identical `run_ablation.py` & `run_ablation_matrix.sh` also in `path_b_benchmark_search/`) |
| `baselines/bird/` | `run_dail_sql.py`, `run_din_sql.py`, `run_chess.py`, `preprocess_chess.py`, `din_sql_prompts.py`, and shared helpers (`bird_ex.py`, `schema_utils.py`, `prepare_split.py`, `evaluate.py`, `bedrock_client.py`) | `sota_comparison/` |
| `baselines/tend/` | `run_dail_mql.py`, `run_din_mql.py`, `run_chess_mql.py`, and `tend_mql_executor.py` | `sota_comparison/` |
| `analysis/` | `compare_ir_offline.py` — offline (no-LLM) NatSQL vs. CrossDB `RelationalQueryArgs` structural coverage analyzer | `sota_comparison/` |

## Environment Variables

Override these if your datasets or workspaces live elsewhere:

| Variable | Used By | Purpose |
|---|---|---|
| `BIRD_DEV_DIR` | `analysis/compare_ir_offline.py` | Directory containing BIRD `dev.json` and `dev_tables.json` |
| `BIRD_DB_ROOT` | `baselines/bird/{bird_ex,run_dail_sql,run_din_sql}.py` | Directory containing BIRD `dev_databases/` SQLite files |
| `SOTA_WORKSPACE` | `baselines/bird/*`, `baselines/tend/*` | Workspace directory holding external baseline repos/outputs (e.g., `chess/repo`) |
| `GORILLA_REPO_ROOT` | `baselines/bird/prepare_split.py` | Root containing `data/bird-benchmark/` and `data/weaviate-gorilla.json` |
| `TEND_EVAL_DIR` | `baselines/tend/tend_mql_executor.py` | Directory containing official `tend_metrics.py` |
| `TEND_DATA_PATH` | `baselines/tend/tend_mql_executor.py` | Path to `TEND.json` |
| `XDG_CACHE_HOME`, `TMPDIR` | `ablations/bird/run_gpu1_ungated_ablation.sh` | Cache/temp directories (default to `$HOME/.cache` and `/tmp`) |

## Quick Checks

```bash
# Syntax check all imported Python and shell scripts
python3 -m py_compile experiments/**/*.py
bash -n experiments/ablations/bird/*.sh

# Offline (no-GPU, no-LLM) IR coverage comparison on BIRD dev
python3 experiments/analysis/compare_ir_offline.py
```

Note: The `baselines/tend/` runners require a running MongoDB instance (default port `27117`) and an OpenAI-compatible LLM server (default `http://localhost:30001/v1`). The `ablations/bird/` shell scripts expect to run inside the legacy `gorilla/` directory layout when invoked directly.
