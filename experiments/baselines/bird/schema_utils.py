"""Schema string builder for BIRD SQLite DBs.

DIN-SQL originally used langchain's `SQLDatabase.from_uri(...).get_table_info_no_throw()`.
We reproduce the same format: CREATE TABLE statements with foreign keys
followed by `/* 3 rows from <table> table: ... */` comments. Output should
be close-enough to what DIN-SQL's prompts expect (schema + sample rows).
"""
from __future__ import annotations

import sqlite3
from functools import lru_cache
from pathlib import Path


def _rows_comment(cur, table: str, n_rows: int = 3) -> str:
    try:
        cur.execute(f"SELECT * FROM \"{table}\" LIMIT {n_rows}")
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall()
    except sqlite3.Error:
        return ""
    if not rows:
        return f"/*\n{n_rows} rows from {table} table:\n{chr(9).join(cols)}\n*/\n"
    lines = [f"{n_rows} rows from {table} table:", "\t".join(cols)]
    for r in rows:
        lines.append("\t".join("" if c is None else str(c) for c in r))
    return "/*\n" + "\n".join(lines) + "\n*/\n"


@lru_cache(maxsize=32)
def build_schema_prompt(db_path: str, n_sample_rows: int = 3) -> str:
    """Build a CREATE-TABLE-style schema dump with sample rows."""
    p = Path(db_path)
    if not p.exists():
        return f"-- database file missing: {db_path}"
    conn = sqlite3.connect(str(p))
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
        tables = cur.fetchall()
        parts: list[str] = []
        for name, create_sql in tables:
            if create_sql is None:
                continue
            parts.append(create_sql.strip())
            parts.append("")
            parts.append(_rows_comment(cur, name, n_sample_rows))
        return "\n".join(parts)
    finally:
        conn.close()


def build_schema_for_db_id(db_root: Path, db_id: str) -> str:
    return build_schema_prompt(str(db_root / db_id / f"{db_id}.sqlite"))
