#!/usr/bin/env python3
"""run_din_mql.py — DIN-SQL adaptation to TEND (MongoDB).

Preserves DIN-SQL's 4-stage decomposed reasoning strategy:
1. Schema Linking: Extract relevant collection and document field paths.
2. Complexity Classification & Decomposition: Classify query as EASY, NON-NESTED,
   or NESTED, decomposing complex multi-stage tasks.
3. Branched MQL Generation: Targeted generation per complexity branch with few-shot examples.
4. Self-Correction & Syntax Verification: Review draft aggregation pipeline, verifying
   stage operators ($match, $group, $unwind, $lookup, $project), bracket balancing,
   and dynamic-key handling ($objectToArray).
"""
from __future__ import annotations

import argparse
import json
import os
import re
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

DIN_FEWSHOT_MQL = {
    "EASY": """/* Question: List all superhero names aligned with 'good', sorted by name ascending. */
db.hero_dossiers.aggregate([
  { "$match": { "attributes.alignment": "good" } },
  { "$sort": { "identity.name": 1 } },
  { "$project": { "hero_name": "$identity.name", "_id": 0 } }
])""",
    "NON-NESTED": """/* Question: What are the names of the active student clubs that have more than 5 registered members? */
db.club_member_accounts_v2.aggregate([
  { "$match": { "club.status": "active" } },
  { "$group": { "_id": "$club.name", "member_count": { "$sum": 1 } } },
  { "$match": { "member_count": { "$gt": 5 } } },
  { "$project": { "club_name": "$_id", "_id": 0 } }
])""",
    "NESTED": """/* Question: Find the top 10 combinations of customer segment and year with the highest total fuel consumption, considering monthly spending records where consumption reaches at least 500. */
db.fuel_customer_spend_profiles.aggregate([
  { "$addFields": { "consumption_arr": { "$objectToArray": { "$ifNull": ["$spend.consumption_by_month", {}] } } } },
  { "$unwind": "$consumption_arr" },
  { "$match": { "consumption_arr.v": { "$gte": 500 } } },
  { "$group": {
      "_id": { "segment": "$identity.segment.value", "year": { "$substrCP": ["$consumption_arr.k", 0, 4] } },
      "total_consumption": { "$sum": "$consumption_arr.v" }
  } },
  { "$sort": { "total_consumption": -1 } },
  { "$limit": 10 },
  { "$project": { "segment": "$_id.segment", "year": "$_id.year", "total_consumption": 1, "_id": 0 } }
])"""
}


def format_schema_summary(schema_by_coll: dict[str, Any], target_coll: str) -> str:
    lines = []
    colls = sorted(schema_by_coll.keys(), key=lambda c: (c != target_coll, c))
    for cname in colls:
        info = schema_by_coll[cname]
        lines.append(f"Collection: {cname}")
        fields = info.get("fields", {})
        for fpath, ftype in sorted(fields.items())[:25]:
            lines.append(f"  {fpath}: {ftype}")
        dyn = info.get("dynamic_keys", [])
        if dyn:
            lines.append(f"  Dynamic maps: {', '.join(dyn)}")
        lines.append("")
    return "\n".join(lines).strip()


def extract_schema_links(text: str) -> list[str]:
    m = re.search(r"Schema_links:\s*\[(.*?)\]", text, re.DOTALL)
    if not m:
        return []
    return [x.strip() for x in m.group(1).split(",") if x.strip()]


def extract_classification_label(text: str) -> str:
    m = re.search(r'Label:\s*"(.*?)"', text)
    if m:
        lbl = m.group(1).upper()
        if "NESTED" in lbl and "NON" not in lbl:
            return "NESTED"
        if "NON" in lbl:
            return "NON-NESTED"
        if "EASY" in lbl:
            return "EASY"
    # Fallback keyword match
    if "NESTED" in text.upper() and "NON-NESTED" not in text.upper():
        return "NESTED"
    if "NON-NESTED" in text.upper():
        return "NON-NESTED"
    return "EASY"


def extract_revised_mql(text: str, default_coll: str) -> str:
    m = re.search(r"Revised_MQL:\s*(.+)", text, re.DOTALL | re.IGNORECASE)
    if m:
        return clean_mql_prediction(m.group(1), default_coll=default_coll)
    return clean_mql_prediction(text, default_coll=default_coll)


def run_din_single_query(
    item: dict[str, Any],
    schema_info: dict[str, Any],
    llm: LLMClient,
) -> tuple[str, dict[str, Any]]:
    question = item["question"]
    db_id = item["db_id"]
    coll_name = item["collection_name"]
    schema_str = format_schema_summary(schema_info, coll_name)

    trace = {}
    tot_in, tot_out = 0, 0
    t0 = time.time()

    # Step 1: Schema Linking
    link_sys = "You are a MongoDB schema linking specialist. Identify the target collection, document fields, and filter values required to answer the question."
    link_user = (
        f"Database: {db_id}\n"
        f"Schema:\n{schema_str}\n\n"
        f"Question: {question}\n\n"
        f"Output in format:\nSchema_links: [collection, field1, field2...]"
    )
    link_res = llm.generate(link_user, system=link_sys, max_tokens=250)
    tot_in += link_res["tokens_in"]
    tot_out += link_res["tokens_out"]
    schema_links = extract_schema_links(link_res.get("text", ""))
    trace["schema_links"] = schema_links

    # Step 2: Complexity Classification
    class_sys = (
        "Classify the MongoDB aggregation difficulty into exactly one of:\n"
        "- \"EASY\": Simple filter, projection, sort, or limit on one collection.\n"
        "- \"NON-NESTED\": Involves grouping ($group), array expansion ($unwind), or lookup ($lookup).\n"
        "- \"NESTED\": Involves multi-level unwind, dynamic key transformations ($objectToArray), or complex sub-aggregations."
    )
    class_user = (
        f"Question: {question}\n"
        f"Schema Links: {', '.join(schema_links)}\n\n"
        f"Output format:\nLabel: \"<EASY|NON-NESTED|NESTED>\""
    )
    class_res = llm.generate(class_user, system=class_sys, max_tokens=150)
    tot_in += class_res["tokens_in"]
    tot_out += class_res["tokens_out"]
    label = extract_classification_label(class_res.get("text", ""))
    trace["classification"] = label

    # Step 3: Targeted Generation
    fewshot_ex = DIN_FEWSHOT_MQL.get(label, DIN_FEWSHOT_MQL["NON-NESTED"])
    gen_sys = (
        "You are an expert MongoDB pipeline generator. Generate a single mongosh query starting with "
        f"db.{coll_name}.aggregate([...]). Output only the aggregation query."
    )
    gen_user = (
        f"Database: {db_id}\n"
        f"Schema:\n{schema_str}\n\n"
        f"Example for {label} query:\n{fewshot_ex}\n\n"
        f"Question: {question}\n"
        f"Schema Links: {', '.join(schema_links)}\n"
        f"Query:"
    )
    gen_res = llm.generate(gen_user, system=gen_sys, max_tokens=1000)
    tot_in += gen_res["tokens_in"]
    tot_out += gen_res["tokens_out"]
    draft_mql = clean_mql_prediction(gen_res.get("text", ""), default_coll=coll_name)
    trace["draft_mql"] = draft_mql

    # Step 4: Self-Correction
    corr_sys = (
        "You are an expert MongoDB pipeline auditor. Review the draft aggregation pipeline for:\n"
        "1. Valid MongoDB stage operators ($match, $project, $group, $unwind, $lookup, $sort, $limit).\n"
        "2. Balanced brackets and valid JSON syntax.\n"
        "3. Correct usage of $objectToArray when dynamic key maps are used.\n"
        "If correct, return it as is. If flawed, rewrite it. Output in format:\n"
        "Revised_MQL:\ndb.<collection>.aggregate([...])"
    )
    corr_user = (
        f"Question: {question}\n"
        f"Draft MQL:\n{draft_mql}\n\n"
        f"Revised_MQL:"
    )
    corr_res = llm.generate(corr_user, system=corr_sys, max_tokens=1000)
    tot_in += corr_res["tokens_in"]
    tot_out += corr_res["tokens_out"]
    final_mql = extract_revised_mql(corr_res.get("text", ""), default_coll=coll_name)
    if not final_mql or "db." not in final_mql:
        final_mql = draft_mql

    elapsed = time.time() - t0
    stats = {
        "tokens_in": tot_in,
        "tokens_out": tot_out,
        "total_tokens": tot_in + tot_out,
        "latency_s": round(elapsed, 2),
        "trace": trace,
    }
    return final_mql, stats


def main():
    parser = argparse.ArgumentParser(description="Run DIN-MQL on TEND benchmark")
    parser.add_argument("--base_url", type=str, default="http://localhost:30001/v1", help="SGLang server base URL")
    parser.add_argument("--model", type=str, default="Qwen/Qwen3.6-27B-FP8", help="Model name")
    parser.add_argument("--output_dir", type=str, default="results/din_mql", help="Output directory")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of queries (for testing)")
    args = parser.parse_args()

    out_dir = WORKSPACE / args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "din_mql_predictions.jsonl"
    report_json_path = out_dir / "din_mql_report.json"
    report_md_path = out_dir / "din_mql_report.md"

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

    executor = TendV2Executor(keep_id=True)
    llm = LLMClient(base_url=args.base_url, model=args.model)

    dataset = load_tend_dataset()
    if args.limit:
        dataset = dataset[:args.limit]
    total_queries = len(dataset)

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
    print(f">>> LAUNCHING DIN-MQL EVALUATION (Target: {total_queries} queries)")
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
            gold_mql = item["gold_mql"]
            schema_info = schema_cache.get(db_id, {})

            pred_mql, stats = run_din_single_query(item, schema_info, llm)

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

            total_tokens_consumed += stats["total_tokens"]
            latencies.append(stats["latency_s"])

            result_entry = {
                "record_id": rec_id,
                "db_id": db_id,
                "question": question,
                "predicted_mql": pred_mql,
                "gold_mql": gold_mql,
                "exc": is_correct,
                "exf1": round(score["exf1"], 4),
                "outcome": outcome,
                "classification": stats["trace"].get("classification", "EASY"),
                "pred_error": pred_err,
                "gold_error": gold_err,
                "tokens_in": stats["tokens_in"],
                "tokens_out": stats["tokens_out"],
                "total_tokens": stats["total_tokens"],
                "latency_s": stats["latency_s"],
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
                    f"(Acc: {cur_acc:.2f}%, {stats['total_tokens']} tok, {stats['latency_s']:.1f}s)",
                    flush=True,
                )

    n_total = len(completed_items)
    acc_pct = (correct_count / n_total * 100) if n_total else 0.0
    mean_lat = sum(latencies) / n_total if n_total else 0.0
    mean_tok = total_tokens_consumed / n_total if n_total else 0.0
    mean_f1 = sum(r.get("exf1", 0.0) for r in completed_items) / n_total if n_total else 0.0

    print("==========================================================================")
    print("DIN-MQL EVALUATION SUMMARY (TEND N=1,210)")
    print(f"Execution Accuracy (EXC): {correct_count} / {n_total} = {acc_pct:.2f}%")
    print(f"Mean Execution F1 (EXF1): {mean_f1:.4f}")
    print(f"Mean Latency:             {mean_lat:.2f}s")
    print(f"Mean Tokens / Query:      {mean_tok:.1f}")
    print(f"Outcome Distribution:     {dict(outcome_counts)}")
    print("==========================================================================")

    report_dict = {
        "pipeline": "DIN-MQL",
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

    md_report = f"""# DIN-MQL Evaluation Report on TEND ($N={n_total}$)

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
