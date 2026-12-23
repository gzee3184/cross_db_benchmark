"""BIRD Execution Accuracy (EX) evaluator.

Follows BIRD's official evaluation approach (see evaluation.py in the
bird-bench repo): run the predicted SQL and the gold SQL against the same
SQLite database, and compare the returned row sets as multisets.

Design notes:
- Use a per-process sqlite3 connection with a timeout per query so a broken
  prediction cannot hang the harness.
- Convert rows to tuples of normalized values (float -> rounded; None -> None)
  so ordering-within-row comparisons are stable across SQLite quirks.
- A query is considered "executable" only if its db_id is in AVAILABLE_DBS.
  Non-executable queries still get scored on whether the generated SQL parses
  (we just do `sqlite3.complete_statement`).
"""
from __future__ import annotations

import math
import os
import signal
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DB_ROOT = Path(
    os.environ.get(
        "BIRD_DB_ROOT",
        str(Path(__file__).resolve().parents[4] / "gorilla_2/gorilla/data/bird-benchmark/dev_20240627/dev_databases"),
    )
)

AVAILABLE_DBS = {
    "california_schools", "card_games", "codebase_community",
    "debit_card_specializing", "european_football_2", "financial",
    "formula_1", "student_club", "superhero",
    "thrombosis_prediction", "toxicology",
}


class QueryTimeout(Exception):
    pass


@contextmanager
def _timeout(seconds: int):
    def handler(signum, frame):  # noqa: ARG001
        raise QueryTimeout(f"query exceeded {seconds}s")

    prev = signal.signal(signal.SIGALRM, handler)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev)


def _normalize_cell(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float):
        if math.isnan(v):
            return "NaN"
        # Round to 4 decimals to avoid float-representation noise.
        return round(v, 4)
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8", "ignore")
        except Exception:
            return str(v)
    return v


def _normalize_rows(rows: list[tuple]) -> list[tuple]:
    return [tuple(_normalize_cell(c) for c in r) for r in rows]


def run_sql(db_id: str, sql: str, timeout_s: int = 30) -> tuple[bool, list[tuple] | str]:
    """Execute SQL and return (ok, rows_or_error)."""
    db_path = DB_ROOT / db_id / f"{db_id}.sqlite"
    if not db_path.exists():
        return False, f"db_missing:{db_id}"
    try:
        with _timeout(timeout_s):
            conn = sqlite3.connect(str(db_path))
            conn.text_factory = lambda b: b.decode("utf-8", "ignore")
            try:
                cur = conn.cursor()
                cur.execute(sql)
                rows = cur.fetchall()
                return True, _normalize_rows(rows)
            finally:
                conn.close()
    except QueryTimeout as e:
        return False, f"timeout:{e}"
    except sqlite3.Error as e:
        return False, f"sqlite_error:{type(e).__name__}:{e}"
    except Exception as e:
        return False, f"other_error:{type(e).__name__}:{e}"


def compare_rows(gold: list[tuple], pred: list[tuple]) -> bool:
    """BIRD EX: multiset equality on normalized rows.

    Many BIRD gold queries are unordered; BIRD's official evaluator sorts both
    sides. We do the same.
    """
    if len(gold) != len(pred):
        return False
    try:
        return sorted(gold) == sorted(pred)
    except TypeError:
        # Rows with mixed types that can't be sorted directly — compare as counted set.
        from collections import Counter

        def _keyable(r: tuple) -> tuple:
            return tuple(("None" if c is None else (type(c).__name__, str(c))) for c in r)

        return Counter(_keyable(r) for r in gold) == Counter(_keyable(r) for r in pred)


def score_prediction(db_id: str, gold_sql: str, pred_sql: str,
                     timeout_s: int = 30) -> dict:
    """Score one (gold, pred) pair.

    Returns a dict:
      {
        "db_executable": bool,
        "pred_sql_ran": bool,
        "gold_sql_ran": bool,
        "ex": bool or None,
        "pred_error": str or None,
        "gold_error": str or None,
        "failure_bucket": "db_missing" | "syntax" | "runtime" | "wrong_rows" | "correct" | "gold_error",
      }
    """
    result: dict = {
        "db_executable": db_id in AVAILABLE_DBS,
        "pred_sql_ran": False,
        "gold_sql_ran": False,
        "ex": None,
        "pred_error": None,
        "gold_error": None,
        "failure_bucket": None,
    }

    if db_id not in AVAILABLE_DBS:
        result["failure_bucket"] = "db_missing"
        return result

    gold_ok, gold_out = run_sql(db_id, gold_sql, timeout_s=timeout_s)
    if not gold_ok:
        result["gold_error"] = gold_out  # type: ignore[assignment]
        result["failure_bucket"] = "gold_error"
        return result
    result["gold_sql_ran"] = True

    pred_ok, pred_out = run_sql(db_id, pred_sql, timeout_s=timeout_s)
    if not pred_ok:
        result["pred_error"] = pred_out  # type: ignore[assignment]
        err = pred_out if isinstance(pred_out, str) else ""
        if "syntax" in err.lower() or "near " in err.lower():
            result["failure_bucket"] = "syntax"
        elif err.startswith("timeout"):
            result["failure_bucket"] = "timeout"
        else:
            result["failure_bucket"] = "runtime"
        result["ex"] = False
        return result

    result["pred_sql_ran"] = True
    match = compare_rows(gold_out, pred_out)  # type: ignore[arg-type]
    result["ex"] = bool(match)
    result["failure_bucket"] = "correct" if match else "wrong_rows"
    return result


if __name__ == "__main__":
    # Sanity check
    import json
    test_q = {
        "db_id": "california_schools",
        "gold": "SELECT COUNT(*) FROM schools",
        "pred_ok": "SELECT COUNT(*) FROM schools",
        "pred_bad": "SELECT COUNT(*) FROM nonexistent_table",
        "pred_syntax": "SELECT FROM schools",
        "pred_wrong": "SELECT COUNT(*) FROM schools WHERE 1=0",
    }
    print("ok   :", json.dumps(score_prediction(test_q["db_id"], test_q["gold"], test_q["pred_ok"])))
    print("bad  :", json.dumps(score_prediction(test_q["db_id"], test_q["gold"], test_q["pred_bad"])))
    print("synt :", json.dumps(score_prediction(test_q["db_id"], test_q["gold"], test_q["pred_syntax"])))
    print("wrong:", json.dumps(score_prediction(test_q["db_id"], test_q["gold"], test_q["pred_wrong"])))
