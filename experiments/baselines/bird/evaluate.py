"""Score DIN-SQL / DAIL-SQL predictions using BIRD EX on the executable subset.

Usage:
    python evaluate.py results/din_sql_predictions.json
    python evaluate.py results/dail_sql_predictions.json

Writes a sidecar *_scored.json with per-query verdicts and prints a summary.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from bird_ex import AVAILABLE_DBS, score_prediction


def evaluate(pred_path: Path) -> dict:
    data = json.loads(pred_path.read_text())
    scored: list[dict] = []
    n_total = len(data)
    exec_subset: list[dict] = []
    total_tokens_in = 0
    total_tokens_out = 0
    total_wall = 0.0
    total_calls = 0

    for rec in data:
        s = score_prediction(rec["db_id"], rec["gold_sql"], rec["predicted_sql"])
        out = {**rec, "eval": s}
        scored.append(out)
        total_tokens_in += rec.get("tokens_in", 0) or 0
        total_tokens_out += rec.get("tokens_out", 0) or 0
        total_wall += rec.get("wall_time_s", 0.0) or 0.0
        total_calls += rec.get("llm_calls", 0) or 0
        if s["db_executable"]:
            exec_subset.append(out)

    # Executable subset metrics
    n_exec = len(exec_subset)
    n_correct = sum(1 for r in exec_subset if r["eval"]["ex"] is True)
    ex_accuracy = n_correct / n_exec if n_exec else 0.0

    buckets = Counter(r["eval"]["failure_bucket"] or "none" for r in scored)

    by_db: dict[str, dict] = {}
    for r in exec_subset:
        d = r["db_id"]
        by_db.setdefault(d, {"total": 0, "correct": 0})
        by_db[d]["total"] += 1
        if r["eval"]["ex"]:
            by_db[d]["correct"] += 1
    for d in by_db.values():
        d["ex_accuracy"] = round(d["correct"] / d["total"], 3) if d["total"] else 0

    summary = {
        "file": str(pred_path),
        "n_total": n_total,
        "n_executable": n_exec,
        "n_non_executable_dbs": n_total - n_exec,
        "bird_ex_on_executable": round(ex_accuracy, 4),
        "n_correct_executable": n_correct,
        "failure_buckets": dict(buckets),
        "by_db": by_db,
        "avg_tokens_in": round(total_tokens_in / n_total, 1) if n_total else 0,
        "avg_tokens_out": round(total_tokens_out / n_total, 1) if n_total else 0,
        "avg_total_tokens": round((total_tokens_in + total_tokens_out) / n_total, 1) if n_total else 0,
        "avg_wall_s": round(total_wall / n_total, 2) if n_total else 0,
        "avg_llm_calls": round(total_calls / n_total, 2) if n_total else 0,
        "total_tokens_in": total_tokens_in,
        "total_tokens_out": total_tokens_out,
        "total_wall_s": round(total_wall, 1),
    }

    out_scored = pred_path.with_name(pred_path.stem + "_scored.json")
    out_scored.write_text(json.dumps(scored, indent=2))
    out_summary = pred_path.with_name(pred_path.stem + "_eval.json")
    out_summary.write_text(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pred_files", nargs="+", help="prediction JSON file(s)")
    args = ap.parse_args()
    for p in args.pred_files:
        print(f"\n=== {p} ===")
        s = evaluate(Path(p))
        print(json.dumps(s, indent=2))


if __name__ == "__main__":
    main()
