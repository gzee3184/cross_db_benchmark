"""Standalone replica of the main pipeline's split logic.

Replicates load_all_queries() + split_queries() from
gorilla_2/gorilla/src/test_gorilla/test_enhanced_pipeline.py with seed=42
and the default (0.05, 0.10, 0.85) ratios.

We only need the BIRD portion for the SOTA text-to-SQL comparison, but
we still split the full queries list so the RNG state matches what the
main pipeline sees (stratified shuffle operates per source, so the BIRD
split is independent of weaviate_gorilla shuffling — but running the
full load keeps the pipeline equivalent intact).

Usage:
    python prepare_split.py
Writes:
    bird_test_split.json  -- 170-ish BIRD test queries (question, SQL, db_id, etc.)
    split_summary.json    -- counts per source/split
"""
from __future__ import annotations

import json
import os
import random
import re
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(os.environ.get("GORILLA_REPO_ROOT", str(Path(__file__).resolve().parents[4] / "gorilla_2/gorilla")))
BIRD_DEV = REPO_ROOT / "data/bird-benchmark/dev_20240627/dev.json"
WEAVIATE_GORILLA = REPO_ROOT / "data/weaviate-gorilla.json"

ALL_DBS = [
    "california_schools", "card_games", "debit_card_specializing",
    "european_football_2", "formula_1", "codebase_community",
    "financial", "student_club", "superhero", "thrombosis_prediction",
    "toxicology",
]

AVAILABLE_DBS = {
    "california_schools", "card_games", "debit_card_specializing",
    "european_football_2", "formula_1",
}


def pascal(n: str) -> str:
    return "".join(p.capitalize() for p in n.split("_"))


def convert_name(db: str, table: str) -> str:
    return f"{pascal(db)}{pascal(table)}"


def extract_sql_tables(sql: str) -> list[str]:
    tables: list[str] = []
    m = re.search(r"FROM\s+(\w+)", sql, re.IGNORECASE)
    if m:
        tables.append(m.group(1))
    tables.extend(re.findall(r"JOIN\s+(\w+)", sql, re.IGNORECASE))
    return tables


def load_all_queries(include_joins: bool = True) -> list[dict]:
    queries: list[dict] = []

    # Weaviate Gorilla (kept so the source-stratified split matches the main run)
    if WEAVIATE_GORILLA.exists():
        data = json.loads(WEAVIATE_GORILLA.read_text())
        for item in data:
            if "ground_truth_query" in item:
                queries.append({
                    "question": item["natural_language_command"],
                    "expected_collection": item["ground_truth_query"].get("target_collection"),
                    "source": "weaviate_gorilla",
                    "has_join": False,
                })

    # BIRD dev
    if BIRD_DEV.exists():
        all_q = json.loads(BIRD_DEV.read_text())
        for idx, q in enumerate(all_q):
            if q["db_id"] not in ALL_DBS:
                continue
            has_join = "JOIN" in q["SQL"].upper()
            if has_join and not include_joins:
                continue
            sql_tables = extract_sql_tables(q["SQL"])
            if not sql_tables:
                continue
            primary_table = sql_tables[0]
            primary_coll = convert_name(q["db_id"], primary_table)
            queries.append({
                "question": q["question"],
                "expected_collection": primary_coll,
                "source": f"bird_{q['db_id']}",
                "has_join": has_join,
                "sql": q["SQL"],
                "db_id": q["db_id"],
                "bird_index": idx,
                "evidence": q.get("evidence", ""),
                "difficulty": q.get("difficulty"),
            })

    return [q for q in queries if q.get("expected_collection")]


def split_queries(queries: list[dict], seed: int = 42, split: str = "test",
                  ratios: tuple[float, float, float] = (0.05, 0.10, 0.85)) -> list[dict]:
    if split == "all":
        return queries
    train_r, dev_r, _ = ratios
    rng = random.Random(seed)

    by_source: dict[str, list[dict]] = defaultdict(list)
    for q in queries:
        by_source[q["source"]].append(q)

    train, dev, test = [], [], []
    for source, group in by_source.items():
        shuffled = list(group)
        rng.shuffle(shuffled)
        n = len(shuffled)
        n_train = max(1, int(n * train_r))
        n_dev = max(1, int(n * dev_r))
        train.extend(shuffled[:n_train])
        dev.extend(shuffled[n_train:n_train + n_dev])
        test.extend(shuffled[n_train + n_dev:])

    if split == "train":
        return train
    if split == "dev":
        return dev
    if split == "test":
        return test
    return queries


def main() -> None:
    # Match the default run: include BIRD JOINs.
    all_q = load_all_queries(include_joins=True)
    test = split_queries(all_q, seed=42, split="test")

    bird_test = [q for q in test if q["source"].startswith("bird_")]
    bird_exec = [q for q in bird_test if q["db_id"] in AVAILABLE_DBS]

    by_source = defaultdict(int)
    for q in test:
        by_source[q["source"]] += 1

    bird_by_db = defaultdict(lambda: {"total": 0, "executable": 0})
    for q in bird_test:
        bird_by_db[q["db_id"]]["total"] += 1
        if q["db_id"] in AVAILABLE_DBS:
            bird_by_db[q["db_id"]]["executable"] += 1

    summary = {
        "seed": 42,
        "ratios": [0.05, 0.10, 0.85],
        "total_all_queries": len(all_q),
        "total_test": len(test),
        "bird_test": len(bird_test),
        "bird_test_executable": len(bird_exec),
        "by_source": dict(sorted(by_source.items())),
        "bird_by_db": {k: dict(v) for k, v in sorted(bird_by_db.items())},
    }

    out_dir = Path(__file__).parent
    (out_dir / "bird_test_split.json").write_text(json.dumps(bird_test, indent=2))
    (out_dir / "split_summary.json").write_text(json.dumps(summary, indent=2))

    print(f"Total queries across sources: {len(all_q)}")
    print(f"Test split size (all sources): {len(test)}")
    print(f"BIRD queries in test split:    {len(bird_test)}")
    print(f"  executable (5 DBs on disk): {len(bird_exec)}")
    print("BIRD by db (test split):")
    for db, c in sorted(bird_by_db.items()):
        avail = " (on disk)" if db in AVAILABLE_DBS else " (missing)"
        print(f"  {db:30s} total={c['total']:4d}{avail}")


if __name__ == "__main__":
    main()
