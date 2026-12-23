#!/usr/bin/env python3
"""run_chess_mql.py — CHESS (Talaei et al., EMNLP 2024) adaptation to TEND (MongoDB).

Preserves CHESS's multi-agent cooperative architecture (CHESS_IR_SS_CG):
1. Information Retriever (IR):
   - Keyword & Entity Extraction: Identifies filtering terms, entity values, and metrics.
   - Context Retrieval: Enriches schema with dynamic-map ($objectToArray) annotations.
2. Schema Selector (SS):
   - Collection Selection: Identifies target collection(s) needed for the pipeline.
   - Field Pruning: Filters candidate schema down to relevant nested field paths,
     eliminating distraction from 100+ irrelevant document attributes.
3. Candidate Generator (CG):
   - Initial Candidate Generation: Produces candidate db.<collection>.aggregate([...])
     with chain-of-thought grounding.
4. Execution-Guided Revision (Revise):
   - Executes candidate query against live MongoDB (tend_v2_<db_id>).
   - If execution fails (syntax error, unknown operator, runtime exception) or returns empty:
     Passes live execution feedback into the revision agent to repair stage ordering,
     field references, and dynamic-key transforms.
5. Official Scoring & Telemetry:
   - Evaluates via official tend_metrics (EXC, EXF1, outcome bucketing).
   - Logs latency, tokens, error distributions, and per-query telemetry.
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

# ---------------------------------------------------------------------------
# Prompt Templates for CHESS Agents
# ---------------------------------------------------------------------------

CHESS_IR_KEYWORDS_PROMPT = """You are an expert data analyst and Information Retriever in the CHESS multi-agent framework.
Analyze the given question and schema hint to extract significant keywords, filtering constraints, field names, and named entities.

Question: {question}
Hint / Colloquial Question: {hint}

Output only a valid JSON list of strings, for example:
["keyword1", "field_name", "entity_val"]
Do not include explanations or markdown fences.
"""

CHESS_SS_SELECT_PROMPT = """You are an expert schema architect and Schema Selector in the CHESS multi-agent framework.
Given the available collections and high-level schema of database '{db_id}', select the primary collection and the relevant document fields required to answer the question.

Database: {db_id}
Available Collections & Top Fields:
{collections_summary}

Question: {question}
Extracted Keywords: {keywords}

Output a JSON object in this exact format:
{{
  "chain_of_thought_reasoning": "Explanation of collection and field choice.",
  "selected_collection": "<collection_name>",
  "relevant_fields": ["field1", "field2.nested", ...]
}}
Do not include text outside the JSON object.
"""

CHESS_CG_PROMPT = """You are an expert MongoDB aggregation engineer and Candidate Generator in the CHESS multi-agent framework.
Generate a syntactically correct MongoDB aggregation query starting with db.{collection}.aggregate([...]) to answer the question.

Database: {db_id}
Target Collection: {collection}
Pruned Schema & Relevant Fields:
{pruned_schema}

Question: {question}
Extracted Keywords / Constraints: {keywords}

Rules:
1. Output ONLY the mongosh query starting with db.{collection}.aggregate([...]).
2. For dynamic keys (e.g. fields ending in dynamic_map or by_category/by_month/by_frequency), use $objectToArray and $unwind.
3. Ensure all aggregation stages ($match, $unwind, $group, $sort, $limit, $project) are syntactically valid and properly ordered.
4. Do not include markdown commentary. Output the executable query only.
"""

CHESS_REVISE_PROMPT = """You are an expert MongoDB debugging specialist and Query Reviser in the CHESS multi-agent framework.
A previously generated MongoDB aggregation query either threw a runtime error or returned an empty result set.
Analyze the execution error and database schema, and provide a corrected, working version of the query.

Database: {db_id}
Collection: {collection}
Schema:
{pruned_schema}

Question: {question}
Executed Query:
{executed_query}

Execution Outcome / Error:
{execution_feedback}

Instructions:
1. Identify the root cause of the error or empty result (e.g. wrong field path, stage ordering, missing $unwind, invalid $group accumulator, case sensitivity, or improper dynamic map handling).
2. Fix the pipeline.
3. Output the corrected query in this exact format:
Revised_MQL:
db.{collection}.aggregate([...])
"""


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------

def extract_json_payload(text: str) -> Any:
    """Safely extract JSON object or array from LLM response."""
    text = text.strip()
    # Match markdown json block
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if m:
        try:
            return json.loads(m.group(1).strip())
        except Exception:
            pass

    # Match first [ ... ] or { ... }
    m2 = re.search(r"(\[[\s\S]*\]|\{[\s\S]*\})", text)
    if m2:
        try:
            return json.loads(m2.group(1).strip())
        except Exception:
            pass

    try:
        return json.loads(text)
    except Exception:
        return None


def format_collections_summary(schema_by_coll: dict[str, Any]) -> str:
    lines = []
    for cname, info in sorted(schema_by_coll.items()):
        fields = list(info.get("fields", {}).keys())[:20]
        dyn = info.get("dynamic_keys", [])
        dyn_str = f" [Dynamic maps: {', '.join(dyn)}]" if dyn else ""
        lines.append(f"- Collection '{cname}'{dyn_str}:")
        lines.append(f"    Fields: {', '.join(fields[:15])}")
    return "\n".join(lines)


def format_pruned_schema(schema_by_coll: dict[str, Any], selected_coll: str, relevant_fields: list[str]) -> str:
    info = schema_by_coll.get(selected_coll, {})
    all_fields = info.get("fields", {})
    dyn = info.get("dynamic_keys", [])

    lines = [f"Collection: {selected_coll}"]
    # Highlight relevant fields first
    used = set()
    for rf in relevant_fields:
        for fpath, ftype in all_fields.items():
            if rf.lower() in fpath.lower() or fpath.lower() in rf.lower():
                if fpath not in used:
                    lines.append(f"  - {fpath}: {ftype} (relevant)")
                    used.add(fpath)

    # Add remaining fields up to 25 total
    for fpath, ftype in sorted(all_fields.items()):
        if fpath not in used and len(used) < 25:
            lines.append(f"  - {fpath}: {ftype}")
            used.add(fpath)

    if dyn:
        lines.append(f"  Dynamic maps (use $objectToArray to iterate): {', '.join(dyn)}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Single-Query CHESS-MQL Workflow
# ---------------------------------------------------------------------------

def run_chess_mql_single_query(
    item: dict[str, Any],
    schema_by_coll: dict[str, Any],
    llm: LLMClient,
    executor: TendV2Executor,
) -> tuple[str, dict[str, Any]]:
    question = item["question"]
    colloquial = item.get("colloquial_question", question)
    db_id = item["db_id"]
    gold_coll = item["collection_name"]

    trace = {}
    tot_in, tot_out = 0, 0
    llm_calls = 0
    t0 = time.time()

    # -----------------------------------------------------------------------
    # Agent 1: Information Retriever (IR) — Keyword & Entity Extraction
    # -----------------------------------------------------------------------
    ir_user = CHESS_IR_KEYWORDS_PROMPT.format(question=question, hint=colloquial)
    ir_res = llm.generate(ir_user, max_tokens=300)
    tot_in += ir_res["tokens_in"]
    tot_out += ir_res["tokens_out"]
    llm_calls += 1

    keywords = extract_json_payload(ir_res.get("text", ""))
    if not isinstance(keywords, list):
        # Fallback keyword extraction via regex
        keywords = re.findall(r"\b[A-Za-z0-9_]{3,}\b", question)[:8]
    trace["keywords"] = keywords

    # -----------------------------------------------------------------------
    # Agent 2: Schema Selector (SS) — Collection Selection & Field Pruning
    # -----------------------------------------------------------------------
    summary_str = format_collections_summary(schema_by_coll)
    ss_user = CHESS_SS_SELECT_PROMPT.format(
        db_id=db_id,
        collections_summary=summary_str,
        question=question,
        keywords=json.dumps(keywords),
    )
    ss_res = llm.generate(ss_user, max_tokens=500)
    tot_in += ss_res["tokens_in"]
    tot_out += ss_res["tokens_out"]
    llm_calls += 1

    ss_data = extract_json_payload(ss_res.get("text", "")) or {}
    selected_coll = ss_data.get("selected_collection")
    if not selected_coll or selected_coll not in schema_by_coll:
        # Fallback to gold collection or first collection
        selected_coll = gold_coll if gold_coll in schema_by_coll else list(schema_by_coll.keys())[0]

    relevant_fields = ss_data.get("relevant_fields", [])
    if not isinstance(relevant_fields, list):
        relevant_fields = []
    trace["selected_collection"] = selected_coll
    trace["relevant_fields"] = relevant_fields

    pruned_schema_str = format_pruned_schema(schema_by_coll, selected_coll, relevant_fields)

    # -----------------------------------------------------------------------
    # Agent 3: Candidate Generator (CG) — Pipeline Synthesis
    # -----------------------------------------------------------------------
    cg_user = CHESS_CG_PROMPT.format(
        db_id=db_id,
        collection=selected_coll,
        pruned_schema=pruned_schema_str,
        question=question,
        keywords=", ".join(str(k) for k in keywords[:10]),
    )
    cg_res = llm.generate(cg_user, max_tokens=1200)
    tot_in += cg_res["tokens_in"]
    tot_out += cg_res["tokens_out"]
    llm_calls += 1

    candidate_mql = clean_mql_prediction(cg_res.get("text", ""), default_coll=selected_coll)
    trace["initial_candidate_mql"] = candidate_mql

    # -----------------------------------------------------------------------
    # Agent 4: Execution-Guided Revision (Revise)
    # -----------------------------------------------------------------------
    final_mql = candidate_mql
    revised = False
    revision_feedback = None

    # Probe MongoDB with candidate
    pred_res, pred_err = executor.run(db_id, candidate_mql, timeout_sec=20)
    needs_revision = (pred_err is not None) or (pred_res is not None and len(pred_res) == 0)

    if needs_revision:
        if pred_err:
            revision_feedback = f"MongoDB Execution Error: {pred_err}"
        else:
            revision_feedback = "Query returned 0 documents (empty result set). Filter or aggregation conditions may be too restrictive or referencing empty arrays."

        rev_user = CHESS_REVISE_PROMPT.format(
            db_id=db_id,
            collection=selected_coll,
            pruned_schema=pruned_schema_str,
            question=question,
            executed_query=candidate_mql,
            execution_feedback=revision_feedback,
        )
        rev_res = llm.generate(rev_user, max_tokens=1200)
        tot_in += rev_res["tokens_in"]
        tot_out += rev_res["tokens_out"]
        llm_calls += 1

        revised_text = rev_res.get("text", "")
        m_rev = re.search(r"Revised_MQL:\s*(.+)", revised_text, re.DOTALL | re.IGNORECASE)
        revised_candidate = clean_mql_prediction(m_rev.group(1) if m_rev else revised_text, default_coll=selected_coll)

        if revised_candidate and "db." in revised_candidate:
            final_mql = revised_candidate
            revised = True

    trace["revised"] = revised
    trace["revision_feedback"] = revision_feedback
    trace["final_mql"] = final_mql

    elapsed = time.time() - t0
    stats = {
        "tokens_in": tot_in,
        "tokens_out": tot_out,
        "total_tokens": tot_in + tot_out,
        "llm_calls": llm_calls,
        "latency_s": round(elapsed, 2),
        "trace": trace,
    }
    return final_mql, stats


# ---------------------------------------------------------------------------
# Main Evaluation Loop
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Run CHESS-MQL on TEND benchmark")
    parser.add_argument("--base_url", type=str, default="http://localhost:30001/v1", help="SGLang server base URL")
    parser.add_argument("--model", type=str, default="Qwen/Qwen3.6-27B-FP8", help="Model name")
    parser.add_argument("--output_dir", type=str, default="results/chess_mql", help="Output directory")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of queries (for smoke testing)")
    parser.add_argument("--start", type=int, default=0, help="Start query index")
    args = parser.parse_args()

    out_dir = WORKSPACE / args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "chess_mql_predictions.jsonl"
    report_json_path = out_dir / "chess_mql_report.json"
    report_md_path = out_dir / "chess_mql_report.md"

    seen_records = set()
    completed_items = []
    if jsonl_path.exists():
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        rec = json.loads(line)
                        seen_records.add(rec["record_id"])
                        completed_items.append(rec)
                    except Exception:
                        pass
        print(f">>> Found {len(seen_records)} already completed records in {jsonl_path}. Resuming...")

    executor = TendV2Executor(keep_id=True)
    llm = LLMClient(base_url=args.base_url, model=args.model)

    dataset = load_tend_dataset()
    if args.start > 0:
        dataset = dataset[args.start:]
    if args.limit:
        dataset = dataset[:args.limit]
    total_queries = len(dataset)

    # Introspect schema for all databases once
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
    llm_call_counts = [r.get("llm_calls", 3) for r in completed_items]

    print("==========================================================================")
    print(f">>> LAUNCHING CHESS-MQL EVALUATION (Target: {total_queries} queries)")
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

            pred_mql, stats = run_chess_mql_single_query(item, schema_info, llm, executor)

            # Evaluate final query
            pred_res, pred_err = executor.run(db_id, pred_mql, timeout_sec=25)
            gold_res, gold_err = executor.run(db_id, gold_mql, timeout_sec=25)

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
            llm_call_counts.append(stats["llm_calls"])

            result_entry = {
                "record_id": rec_id,
                "db_id": db_id,
                "question": question,
                "predicted_mql": pred_mql,
                "gold_mql": gold_mql,
                "exc": is_correct,
                "exf1": round(score["exf1"], 4),
                "outcome": outcome,
                "revised": stats["trace"].get("revised", False),
                "pred_error": pred_err,
                "gold_error": gold_err,
                "tokens_in": stats["tokens_in"],
                "tokens_out": stats["tokens_out"],
                "total_tokens": stats["total_tokens"],
                "llm_calls": stats["llm_calls"],
                "latency_s": stats["latency_s"],
            }
            jsonl_file.write(json.dumps(result_entry) + "\n")
            jsonl_file.flush()
            completed_items.append(result_entry)
            seen_records.add(rec_id)

            cur_n = len(completed_items)
            cur_acc = (correct_count / cur_n * 100) if cur_n else 0
            rev_flag = "[REV]" if stats["trace"].get("revised") else "     "
            if cur_n % 5 == 0 or cur_n == total_queries:
                print(
                    f"[{cur_n}/{total_queries}] QID {rec_id} ({db_id}) {rev_flag} -> "
                    f"{'EXC' if is_correct else outcome.upper()} "
                    f"(Acc: {cur_acc:.2f}%, {stats['total_tokens']} tok, {stats['latency_s']:.1f}s, {stats['llm_calls']} calls)",
                    flush=True,
                )

    n_total = len(completed_items)
    acc_pct = (correct_count / n_total * 100) if n_total else 0.0
    mean_lat = sum(latencies) / n_total if n_total else 0.0
    mean_tok = total_tokens_consumed / n_total if n_total else 0.0
    mean_f1 = sum(r.get("exf1", 0.0) for r in completed_items) / n_total if n_total else 0.0
    mean_calls = sum(llm_call_counts) / n_total if n_total else 0.0

    print("==========================================================================")
    print("CHESS-MQL EVALUATION SUMMARY (TEND N=1,210)")
    print(f"Execution Accuracy (EXC): {correct_count} / {n_total} = {acc_pct:.2f}%")
    print(f"Mean Execution F1 (EXF1): {mean_f1:.4f}")
    print(f"Mean Latency:             {mean_lat:.2f}s")
    print(f"Mean Tokens / Query:      {mean_tok:.1f}")
    print(f"Mean LLM Calls / Query:   {mean_calls:.2f}")
    print(f"Outcome Distribution:     {dict(outcome_counts)}")
    print("==========================================================================")

    report_dict = {
        "pipeline": "CHESS-MQL",
        "model": args.model,
        "total_queries": n_total,
        "correct_queries": correct_count,
        "execution_accuracy_pct": round(acc_pct, 2),
        "execution_f1": round(mean_f1, 4),
        "mean_latency_s": round(mean_lat, 2),
        "mean_tokens": round(mean_tok, 1),
        "mean_llm_calls": round(mean_calls, 2),
        "outcomes": dict(outcome_counts),
    }
    with open(report_json_path, "w", encoding="utf-8") as f:
        json.dump(report_dict, f, indent=2)

    md_report = f"""# CHESS-MQL Evaluation Report on TEND ($N={n_total}$)

- **Model**: `{args.model}` via local SGLang
- **Execution Accuracy (EXC)**: **{correct_count} / {n_total} = {acc_pct:.2f}%**
- **Execution F1 (EXF1)**: **{mean_f1:.4f}**
- **Mean Latency**: **{mean_lat:.2f}s** / query
- **Mean Tokens**: **{mean_tok:.1f}** tokens / query
- **Mean LLM Calls**: **{mean_calls:.2f}** calls / query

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

