#!/usr/bin/env python3
"""run_dail_mql.py — DAIL-SQL adaptation to TEND (MongoDB).

Preserves DAIL-SQL's core methodology:
1. Schema Representation: Full schema listing with collection name, document field paths,
   and dynamic-key signatures.
2. Few-shot In-Context Examples: k-shot demonstration of natural language question -> MQL
   aggregation pipeline.
3. Single-Turn Generation: Direct generation of db.<collection>.aggregate([...]).
4. Execution & Official Scoring: Executes against live MongoDB (tend_v2_<db_id>) and
   evaluates via official tend_metrics (EXC, EXF1, outcome classification).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

WORKSPACE = Path(os.environ.get("SOTA_WORKSPACE", str(Path(__file__).resolve().parent)))
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from tend_mql_executor import (
    LLMClient,
    MONGO_PORT,
    TendV2Executor,
    clean_mql_prediction,
    introspect_db_schema,
    load_tend_dataset,
    tend_metrics,
)

DAIL_FEWSHOT_EXAMPLES = [
    {
        "db_id": "student_club",
        "question": "What are the names of the active student clubs that have more than 5 registered members?",
        "mql": 'db.club_member_accounts_v2.aggregate([\n  {\n    "$match": {\n      "club.status": "active"\n    }\n  },\n  {\n    "$group": {\n      "_id": "$club.name",\n      "member_count": {\n        "$sum": 1\n      }\n    }\n  },\n  {\n    "$match": {\n      "member_count": {\n        "$gt": 5\n      }\n    }\n  },\n  {\n    "$project": {\n      "club_name": "$_id",\n      "_id": 0\n    }\n  }\n])',
    },
    {
        "db_id": "card_games",
        "question": "List all card names and their rarity from the 'Alpha' set where the converted mana cost is at least 4, sorted by rarity descending.",
        "mql": 'db.card_print_dossiers.aggregate([\n  {\n    "$match": {\n      "set.name": "Alpha",\n      "metrics.cmc": {\n        "$gte": 4\n      }\n    }\n  },\n  {\n    "$sort": {\n      "attributes.rarity": -1\n    }\n  },\n  {\n    "$project": {\n      "card_name": "$identity.name",\n      "rarity": "$attributes.rarity",\n      "_id": 0\n    }\n  }\n])',
    },
    {
        "db_id": "financial",
        "question": "Find the total loan payment amount received grouped by district region for accounts with an approved loan.",
        "mql": 'db.account_ledgers.aggregate([\n  {\n    "$match": {\n      "loan.status": "approved"\n    }\n  },\n  {\n    "$group": {\n      "_id": "$district_context.region",\n      "total_received": {\n        "$sum": "$loan.summary.received_amount"\n      }\n    }\n  },\n  {\n    "$project": {\n      "region": "$_id",\n      "total_received": 1,\n      "_id": 0\n    }\n  }\n])',
    },
]


def format_dail_schema(schema_by_coll: dict[str, Any], target_coll: str) -> str:
    lines = []
    # Place target collection first
    colls = sorted(schema_by_coll.keys(), key=lambda c: (c != target_coll, c))
    for cname in colls:
        info = schema_by_coll[cname]
        lines.append(f"Collection: {cname}")
        fields = info.get("fields", {})
        # Show top 30 representative fields
        for fpath, ftype in sorted(fields.items())[:30]:
            lines.append(f"  - {fpath}: {ftype}")
        dyn = info.get("dynamic_keys", [])
        if dyn:
            lines.append(f"  Dynamic maps (use $objectToArray to iterate): {', '.join(dyn)}")
        lines.append("")
    return "\n".join(lines).strip()


def build_dail_prompt(question: str, db_id: str, target_coll: str, schema_by_coll: dict[str, Any]) -> tuple[str, str]:
    system_prompt = (
        "You are an expert MongoDB data engineer specializing in MQL aggregation pipelines. "
        "Answer the question by generating a valid, syntactically correct MongoDB aggregation query. "
        "Follow these rules:\n"
        "1. Output ONLY the mongosh query starting with db.<collection>.aggregate([...]).\n"
        "2. For dynamic keys (e.g. fields ending in dynamic_map or by_category/by_frequency), "
        "use $objectToArray and $unwind to extract keys and values.\n"
        "3. Do not include markdown commentary or explanations. Output the executable query only."
    )

    schema_str = format_dail_schema(schema_by_coll, target_coll)

    examples_block = ""
    for ex in DAIL_FEWSHOT_EXAMPLES:
        if ex["db_id"] != db_id:
            examples_block += f"/* Question: {ex['question']} */\n{ex['mql']}\n\n"

    human_prompt = (
        f"/* Given the following MongoDB database schema for {db_id}: */\n\n"
        f"{schema_str}\n\n"
        f"{examples_block}"
        f"/* Answer the following question: {question} */\n"
        f"db.{target_coll}.aggregate(["
    )
    return system_prompt, human_prompt


def main():
    parser = argparse.ArgumentParser(description="Run DAIL-MQL on TEND benchmark")
    parser.add_argument("--base_url", type=str, default="http://localhost:30001/v1", help="SGLang server base URL")
    parser.add_argument("--model", type=str, default="Qwen/Qwen3.6-27B-FP8", help="Model name")
    parser.add_argument("--output_dir", type=str, default="results/dail_mql", help="Output directory")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of queries (for testing)")
    args = parser.parse_args()

    out_dir = WORKSPACE / args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "dail_mql_predictions.jsonl"
    report_json_path = out_dir / "dail_mql_report.json"
    report_md_path = out_dir / "dail_mql_report.md"

    # Load existing progress
    seen_records = set()
    completed_items = []
    if jsonl_path.exists():
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    seen_records.add(rec["record_id"])
                    completed_items.append(rec)
        print(f">>> Found {len(seen_records)} already completed records in {jsonl_path}. Resuming...")

    print(">>> Initializing MongoDB executor and schema cache...")
    executor = TendV2Executor(keep_id=True)
    llm = LLMClient(base_url=args.base_url, model=args.model)

    print(">>> Loading TEND dataset (1,210 questions)...")
    dataset = load_tend_dataset()
    if args.limit:
        dataset = dataset[:args.limit]
    total_queries = len(dataset)
    print(f">>> Total queries to process: {total_queries}")

    # Pre-cache schemas by db_id
    schema_cache = {}
    db_ids = sorted(set(q["db_id"] for q in dataset))
    for db_id in db_ids:
        schema_cache[db_id] = introspect_db_schema(executor.client, db_id)

    outcome_counts = defaultdict(int)
    correct_count = sum(1 for r in completed_items if r.get("exc", False))
    for r in completed_items:
        outcome_counts[r.get("outcome", "unknown")] += 1

    total_tokens_consumed = sum(r.get("total_tokens", 0) for r in completed_items)
    latencies = [r.get("latency_s", 0.0) for r in completed_items]

    print("==========================================================================")
    print(f">>> LAUNCHING DAIL-MQL EVALUATION (Target: {total_queries} queries)")
    print(f">>> Model:    {args.model} via {args.base_url}")
    print(f">>> Database: MongoDB on port {MONGO_PORT}")
    print(f">>> Output:   {jsonl_path}")
    print("==========================================================================")

    with open(jsonl_path, "a", encoding="utf-8") as jsonl_file:
        for idx, item in enumerate(dataset):
            rec_id = item["record_id"]
            if rec_id in seen_records:
                continue

            db_id = item["db_id"]
            question = item["question"]
            coll_name = item["collection_name"]
            gold_mql = item["gold_mql"]

            schema_info = schema_cache.get(db_id, {})
            sys_prompt, human_prompt = build_dail_prompt(question, db_id, coll_name, schema_info)

            # Generate candidate MQL
            llm_res = llm.generate(human_prompt, system=sys_prompt, temperature=0.0, max_tokens=1200)
            raw_text = (llm_res.get("text") or "").strip()
            if "db." in raw_text:
                pred_text = raw_text
            elif raw_text.startswith("aggregate"):
                pred_text = f"db.{coll_name}.{raw_text}"
            elif raw_text.startswith("["):
                pred_text = f"db.{coll_name}.aggregate({raw_text})"
            else:
                pred_text = f"db.{coll_name}.aggregate([{raw_text}"
            pred_mql = clean_mql_prediction(pred_text, default_coll=coll_name)

            # Execute predictions and gold MQL
            pred_res, pred_err = executor.run(db_id, pred_mql, timeout_sec=20)
            gold_res, gold_err = executor.run(db_id, gold_mql, timeout_sec=20)

            score = tend_metrics.score_record(
                gold_mql=gold_mql,
                gold_result=gold_res,
                gold_error=gold_err,
                pred_mql=pred_mql,
                pred_result=pred_res,
                pred_error=pred_err,
            )

            is_correct = bool(score["exc"])
            outcome = score["outcome"]
            outcome_counts[outcome] += 1
            if is_correct:
                correct_count += 1

            total_tokens_consumed += llm_res["total_tokens"]
            latencies.append(llm_res["latency_s"])

            result_entry = {
                "record_id": rec_id,
                "db_id": db_id,
                "question": question,
                "predicted_mql": pred_mql,
                "gold_mql": gold_mql,
                "exc": is_correct,
                "exf1": round(score["exf1"], 4),
                "outcome": outcome,
                "pred_error": pred_err,
                "gold_error": gold_err,
                "tokens_in": llm_res["tokens_in"],
                "tokens_out": llm_res["tokens_out"],
                "total_tokens": llm_res["total_tokens"],
                "latency_s": round(llm_res["latency_s"], 2),
            }
            jsonl_file.write(json.dumps(result_entry) + "\n")
            jsonl_file.flush()
            completed_items.append(result_entry)
            seen_records.add(rec_id)

            cur_n = len(completed_items)
            cur_acc = (correct_count / cur_n * 100) if cur_n else 0
            if cur_n % 10 == 0 or cur_n == total_queries:
                print(
                    f"[{cur_n}/{total_queries}] QID {rec_id} ({db_id}) -> "
                    f"{'EXC' if is_correct else outcome.upper()} "
                    f"(Acc: {cur_acc:.2f}%, {llm_res['total_tokens']} tok, {llm_res['latency_s']:.1f}s)",
                    flush=True,
                )

    # Final summary calculations
    n_total = len(completed_items)
    acc_pct = (correct_count / n_total * 100) if n_total else 0.0
    mean_lat = sum(latencies) / n_total if n_total else 0.0
    mean_tok = total_tokens_consumed / n_total if n_total else 0.0
    mean_f1 = sum(r.get("exf1", 0.0) for r in completed_items) / n_total if n_total else 0.0

    print("==========================================================================")
    print("DAIL-MQL EVALUATION SUMMARY (TEND N=1,210)")
    print(f"Execution Accuracy (EXC): {correct_count} / {n_total} = {acc_pct:.2f}%")
    print(f"Mean Execution F1 (EXF1): {mean_f1:.4f}")
    print(f"Mean Latency:             {mean_lat:.2f}s")
    print(f"Mean Tokens / Query:      {mean_tok:.1f}")
    print(f"Outcome Distribution:     {dict(outcome_counts)}")
    print("==========================================================================")

    # Save reports
    report_dict = {
        "pipeline": "DAIL-MQL",
        "model": args.model,
        "total_queries": n_total,
        "correct_queries": correct_count,
        "execution_accuracy_pct": round(acc_pct, 2),
        "execution_f1": round(mean_f1, 4),
        "mean_latency_s": round(mean_lat, 2),
        "mean_tokens": round(mean_tok, 1),
        "outcomes": dict(outcome_counts),
    }
    with open(report_json_path, "w", encoding="utf-8") as f:
        json.dump(report_dict, f, indent=2)

    md_report = f"""# DAIL-MQL Evaluation Report on TEND ($N={n_total}$)

- **Model**: `{args.model}` via local SGLang
- **Execution Accuracy (EXC)**: **{correct_count} / {n_total} = {acc_pct:.2f}%**
- **Execution F1 (EXF1)**: **{mean_f1:.4f}**
- **Mean Latency**: **{mean_lat:.2f}s** / query
- **Mean Tokens**: **{mean_tok:.1f}** tokens / query

### Outcome Distribution
| Outcome Bucket | Count | Percentage |
|---|---:|---:|
"""
    for out, cnt in sorted(outcome_counts.items(), key=lambda x: -x[1]):
        md_report += f"| `{out}` | {cnt} | {cnt/n_total*100:.2f}% |\n"

    with open(report_md_path, "w", encoding="utf-8") as f:
        f.write(md_report)
    print(f">>> Saved reports to {report_json_path} and {report_md_path}")


if __name__ == "__main__":
    main()
