"""Run DIN-SQL (Pourreza & Rafiei, 2023) with Claude Sonnet 4.6 via Bedrock.

Methodology — preserved as closely as possible from the original BIRD
implementation (DIN-SQL_BIRD.py):

  1. Schema linking: extract the columns/FKs/values relevant to the question.
  2. Difficulty classification: label the query as EASY / NON-NESTED / NESTED
     and, for nested cases, decompose into sub-questions.
  3. SQL generation: prompt branches on difficulty (easy / non-nested / nested
     templates), each with its own few-shot examples.
  4. Self-correction: a final pass that reviews the generated SQL and may
     rewrite it.

We reuse the original few-shot prompts verbatim (via din_sql_prompts.py).
The only substitution is the LLM backend: instead of langchain's
ChatOpenAI(gpt-4-32k), we call Bedrock Converse with
us.anthropic.claude-sonnet-4-6. Temperature is kept at 0 as in the
original.

Output: results/din_sql_predictions.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from bedrock_client import CallStats, converse
from din_sql_prompts import PROMPTS
from schema_utils import build_schema_for_db_id

BIRD_DB_ROOT = Path(
    os.environ.get("BIRD_DB_ROOT", str(Path(__file__).resolve().parents[4] / "gorilla_2/gorilla/data/bird-benchmark/dev_20240627/dev_databases"))
)
WORKSPACE = Path(os.environ.get("SOTA_WORKSPACE", str(Path(__file__).resolve().parents[4] / "sota_comparison")))
AVAILABLE_DBS = {
    "california_schools", "card_games", "codebase_community",
    "debit_card_specializing", "european_football_2", "financial",
    "formula_1", "student_club", "superhero",
    "thrombosis_prediction", "toxicology",
}


# ---------------------------------------------------------------------------
# Extract helpers — mirror DIN-SQL_BIRD.py
# ---------------------------------------------------------------------------

def extract_schema_links(text: str) -> list[str]:
    m = re.search(r"Schema_links:\s*\[(.*?)\]", text, re.DOTALL)
    if not m:
        return []
    return [x.strip() for x in m.group(1).split(",")]


def extract_label_and_sub_questions(text: str) -> tuple[str | None, list[str]]:
    label_m = re.search(r'Label:\s*"(.*?)"', text)
    subs_m = re.search(r"sub_questions:\s*\[(.*?)\]", text, re.DOTALL)
    label = label_m.group(1) if label_m else None
    subs = []
    if subs_m:
        subs = [s.strip() for s in subs_m.group(1).split(",")]
    return label, subs


_SQL_STARTERS = (
    "SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP",
)


def _strip_fences(text: str) -> str:
    """Remove ```sql ... ``` fences, keeping inner SQL."""
    m = re.search(r"```(?:sql)?\s*(.+?)```", text, re.DOTALL | re.IGNORECASE)
    return m.group(1) if m else text


def _extract_after_label(text: str, label: str) -> str | None:
    """Find content after `Label:` that starts with a SQL keyword, optionally
    wrapped in ```sql fences, and run until a blank line or EOT."""
    pat = rf"{label}:\s*(.+?)(?:\n\n[A-Z]|\Z)"
    m = re.search(pat, text, re.DOTALL)
    if not m:
        return None
    chunk = _strip_fences(m.group(1)).strip()
    # Drop leading commentary lines until a SQL-starting line.
    lines = chunk.splitlines()
    keep: list[str] = []
    started = False
    for ln in lines:
        s = ln.strip()
        if not started:
            if any(s.upper().startswith(k) for k in _SQL_STARTERS):
                started = True
                keep.append(ln)
            continue
        # Stop at a blank line after SQL has started
        if not s and keep:
            break
        keep.append(ln)
    cleaned = "\n".join(keep).strip()
    return cleaned or None


def _extract_bare_sql(text: str) -> str | None:
    """Last-resort: find the last SQL statement anywhere in the text."""
    text = _strip_fences(text)
    # Find any SQL-starting line; take from there to blank line or end.
    matches = list(re.finditer(r"(?mi)^\s*(SELECT|WITH)\b", text))
    if not matches:
        return None
    start = matches[-1].start()
    tail = text[start:]
    # Cut at double-newline or explicit marker lines.
    parts = re.split(r"\n\n|^[A-Z][a-z]+:\s", tail, flags=re.MULTILINE)
    return parts[0].strip() if parts else tail.strip()


def extract_sql_query(text: str) -> str | None:
    if text is None:
        return None
    return _extract_after_label(text, "SQL") or _extract_bare_sql(text)


def extract_revised_sql_query(text: str) -> str | None:
    if text is None:
        return None
    return (
        _extract_after_label(text, "Revised_SQL")
        or _extract_after_label(text, "SQL")
        or _extract_bare_sql(text)
    )


def oneline(sql: str | None) -> str:
    if not sql:
        return "SELECT 1"  # placeholder; clearly wrong, won't match any gold
    return sql.replace("\n", " ").replace("\r", " ").strip().rstrip(";")


# ---------------------------------------------------------------------------
# One-pass driver — 4 Bedrock calls per query in the happy path.
# ---------------------------------------------------------------------------

def call(system_template: str, human_template: str, stats: CallStats,
         **fields: Any) -> str:
    """Apply str.format on the human template and call Bedrock with the
    system template as the system message — mirrors langchain's
    SystemMessage+HumanMessage chat shape used by DIN-SQL.
    """
    prompt = human_template.format(**fields)
    return converse(prompt, system=system_template, temperature=0.0,
                    max_tokens=2048, stats=stats)


def run_one(query: dict, stats: CallStats) -> dict:
    db_id = query["db_id"]
    question = query["question"]
    hint = str(query.get("evidence", "") or "")
    columns_descriptions = ""  # description CSVs aren't on disk; DIN-SQL
                                # would normally parse them, but the schema
                                # dump already carries column names.
    schema = build_schema_for_db_id(BIRD_DB_ROOT, db_id)

    trace: dict[str, Any] = {}

    # 1) Schema linking
    link_out = call(
        PROMPTS["SYSTEM_SCHEMA_LINKING_TEMPLATE"],
        PROMPTS["HUMAN_SCHEMA_LINKING_TEMPLATE"],
        stats,
        schema=schema, hint=hint, question=question,
        columns_descriptions=columns_descriptions,
    )
    schema_links = extract_schema_links(link_out)
    trace["schema_linking"] = link_out[-400:]
    trace["schema_links"] = schema_links

    # 2) Classification
    classif_out = call(
        PROMPTS["SYSTEM_CLASSIFICATION_TEMPLATE"],
        PROMPTS["HUMAN_CLASSIFICATION_TEMPLATE"],
        stats,
        schema=schema, hint=hint, question=question,
        columns_descriptions=columns_descriptions,
        schema_links=schema_links,
    )
    label, sub_questions = extract_label_and_sub_questions(classif_out)
    trace["classification"] = classif_out[-400:]
    trace["label"] = label

    # 3) Branched SQL generation
    sql: str | None = None
    if label and "EASY" in label:
        gen_out = call(
            PROMPTS["SYSTEM_EASY_CLASS_TEMPLATE"],
            PROMPTS["HUMAN_EASY_CLASS_TEMPLATE"],
            stats,
            schema=schema, hint=hint, question=question,
            columns_descriptions=columns_descriptions,
            schema_links=schema_links,
        )
        sql = extract_sql_query(gen_out)
    elif label and "NON-NESTED" in label:
        gen_out = call(
            PROMPTS["SYSTEM_NON_NESTED_CLASS_TEMPLATE"],
            PROMPTS["HUMAN_NON_NESTED_CLASS_TEMPLATE"],
            stats,
            schema=schema, hint=hint, question=question,
            columns_descriptions=columns_descriptions,
            schema_links=schema_links,
        )
        sql = extract_sql_query(gen_out)
    else:  # NESTED (and default)
        gen_out = call(
            PROMPTS["SYSTEM_NESTED_CLASS_TEMPLATE"],
            PROMPTS["HUMAN_NESTED_CLASS_TEMPLATE"],
            stats,
            schema=schema, hint=hint, question=question,
            columns_descriptions=columns_descriptions,
            schema_links=schema_links,
            sub_questions=sub_questions,
        )
        sql = extract_sql_query(gen_out)
    trace["sql_generation"] = gen_out[-400:]
    trace["sql_pre_correction"] = sql

    # 4) Self-correction
    corr_out = call(
        PROMPTS["SYSTEM_SELF_CORRECTION_PROMPT"],
        PROMPTS["HUMAN_SELF_CORRECTION_PROMPT"],
        stats,
        schema=schema, hint=hint, question=question,
        columns_descriptions=columns_descriptions,
        sql_query=(sql or ""),
    )
    revised = extract_revised_sql_query(corr_out)
    trace["self_correction"] = corr_out[-400:]

    final_sql = revised or sql
    return {"predicted_sql": oneline(final_sql), "trace": trace}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(WORKSPACE / "bird_test_split.json"))
    ap.add_argument("--out", default=str(WORKSPACE / "results/din_sql_predictions.json"))
    ap.add_argument("--limit", type=int, default=None,
                    help="Process only first N queries (for testing)")
    ap.add_argument("--delay", type=float, default=0.5,
                    help="Sleep seconds between queries")
    ap.add_argument("--executable-only", action="store_true", default=True,
                    help="Run only on queries whose db_id has a SQLite file on disk")
    ap.add_argument("--resume", action="store_true",
                    help="Skip bird_index values already present in the output file")
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    queries = json.loads(Path(args.input).read_text())
    if args.executable_only:
        queries = [q for q in queries if q["db_id"] in AVAILABLE_DBS]
    if args.limit is not None:
        queries = queries[: args.limit]

    # Load any partial results for resume
    results: list[dict] = []
    done_indices: set[int] = set()
    if args.resume and out_path.exists():
        try:
            results = json.loads(out_path.read_text())
            done_indices = {r["bird_index"] for r in results if "bird_index" in r}
        except Exception:
            results, done_indices = [], set()

    stats = CallStats()
    total_start = time.perf_counter()
    n_processed = 0
    n_total = len(queries)
    for i, q in enumerate(queries):
        if q["bird_index"] in done_indices:
            continue
        n_processed += 1
        per_q_start = time.perf_counter()
        before = (stats.input_tokens, stats.output_tokens, stats.n_calls)
        try:
            out = run_one(q, stats)
            predicted = out["predicted_sql"]
            trace = out["trace"]
            err = None
        except Exception as e:
            predicted = "SELECT 1"
            trace = {"error": f"{type(e).__name__}: {e}"}
            err = str(e)
        per_q_elapsed = time.perf_counter() - per_q_start
        after = (stats.input_tokens, stats.output_tokens, stats.n_calls)
        rec = {
            "bird_index": q["bird_index"],
            "db_id": q["db_id"],
            "question": q["question"],
            "evidence": q.get("evidence", ""),
            "gold_sql": q["sql"],
            "predicted_sql": predicted,
            "trace": trace,
            "error": err,
            "tokens_in": after[0] - before[0],
            "tokens_out": after[1] - before[1],
            "llm_calls": after[2] - before[2],
            "wall_time_s": round(per_q_elapsed, 3),
        }
        results.append(rec)

        # Periodic checkpoint
        if (i + 1) % 10 == 0 or i + 1 == len(queries):
            out_path.write_text(json.dumps(results, indent=2))
            elapsed = time.perf_counter() - total_start
            rate = n_processed / elapsed if elapsed > 0 else 0
            eta = (n_total - i - 1) / rate if rate > 0 else 0
            print(f"[{i+1}/{n_total}] db={q['db_id']} tokens_in={rec['tokens_in']} "
                  f"tokens_out={rec['tokens_out']} t={rec['wall_time_s']:.1f}s "
                  f"rate={rate:.2f}q/s eta={eta/60:.1f}min")
        time.sleep(args.delay)

    out_path.write_text(json.dumps(results, indent=2))
    summary = {
        "system": "DIN-SQL",
        "model": "us.anthropic.claude-sonnet-4-6",
        "n_queries": len(results),
        "wall_time_s": round(time.perf_counter() - total_start, 2),
        "call_stats": stats.to_dict(),
    }
    (out_path.parent / "din_sql_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
