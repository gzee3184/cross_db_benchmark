# CrossDB Documentation

Start here to navigate the repository docs without hunting through duplicates.

## Core Documentation

| Doc | What It Covers |
|---|---|
| [`RESULTS.md`](RESULTS.md) | **Canonical** BIRD + TEND results, ablations, model comparisons, and metric/column glossary |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | End-to-end pipeline design, typed IR schema (`RelationalQueryArgs` / `DocumentQueryArgs`), and worked `NL → IR → SQL` example |
| [`DATA.md`](DATA.md) | Dataset schemas, BIRD/TEND layouts, and setup notes |
| [`CROSSDB_NOVELTY_AND_RELATED_WORK.md`](CROSSDB_NOVELTY_AND_RELATED_WORK.md) | Novelty claims, adversarial literature review, adaptive routing details, and offline IR coverage |

## Detailed Result Breakdowns (`docs/results/`)

- [`results/SOTA BIRD.md`](results/SOTA%20BIRD.md) — BIRD dev (`N=1,534`) comparison against SOTA baselines and models
- [`results/BIRD ablations.md`](results/BIRD%20ablations.md) — Component knockout ablations on BIRD
- [`results/BIRD Analysis.md`](results/BIRD%20Analysis.md) — Per-database and difficulty breakdowns on BIRD
- [`results/SOTA TEND.md`](results/SOTA%20TEND.md) — TEND dev (`N=1,210`) comparison against MQL baselines
- [`results/TEND analysis.md`](results/TEND%20analysis.md) — Per-database and failure analysis on TEND

## Experiments & Code

- [`../experiments/README.md`](../experiments/README.md) — Compartmentalized ablation, external baseline, and offline IR analysis scripts (with no machine-specific paths)
- [`../results/README.md`](../results/README.md) — Guide to raw JSON/log artifacts under `results/`

## Archive

- [`archive/pre_consolidation_2026-12-23/`](archive/pre_consolidation_2026-12-23/) — Untouched backup of all docs and `results/RESULTS.md` prior to the 2026-12-23 consolidation.
