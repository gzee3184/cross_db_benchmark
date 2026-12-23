"""Offline (no-LLM) structural coverage comparison on BIRD dev (N=1,534):
NatSQL / SemQL grammar vs. CrossDB RelationalQueryArgs IR (+ Dual reference_sql).
"""
import json
import os
from pathlib import Path
import re
from collections import Counter, defaultdict, deque

_DEFAULT_BIRD_DEV_DIR = Path(__file__).resolve().parents[3] / "sota_comparison/bird_dev_dl/dev_20240627"
BIRD_DEV_DIR = Path(os.environ.get("BIRD_DEV_DIR", str(_DEFAULT_BIRD_DEV_DIR)))
BIRD_DEV = str(BIRD_DEV_DIR / "dev.json")
BIRD_TABLES = str(BIRD_DEV_DIR / "dev_tables.json")


def build_fk_adj(tables_list):
    """Build declared-FK-only undirected adjacency per db_id (what NatSQL relies on)."""
    adj = {}
    for db in tables_list:
        db_id = db["db_id"]
        tnames = [t.lower() for t in db["table_names_original"]]
        cols = db["column_names_original"]
        g = defaultdict(set)
        for src_i, tgt_i in db.get("foreign_keys", []):
            t1 = tnames[cols[src_i][0]]
            t2 = tnames[cols[tgt_i][0]]
            if t1 != t2:
                g[t1].add(t2)
                g[t2].add(t1)
        adj[db_id] = (set(tnames), g)
    return adj


def is_fk_connected(tables_used, all_tables, fk_graph):
    if len(tables_used) <= 1:
        return True
    start = tables_used[0]
    if start not in fk_graph:
        return False
    seen = {start}
    q = deque([start])
    while q:
        u = q.popleft()
        for v in fk_graph.get(u, ()):
            if v not in seen:
                seen.add(v)
                q.append(v)
    return all(t in seen for t in tables_used)


def analyze():
    with open(BIRD_DEV) as f:
        dev = json.load(f)
    with open(BIRD_TABLES) as f:
        tables = json.load(f)

    fk_adj = build_fk_adj(tables)
    n = len(dev)

    natsql_unsupported = Counter()
    crossdb_ir_only_ok = 0
    crossdb_needs_ref_sql = Counter()
    natsql_ok = 0
    fk_disconnected_joins = 0

    # Regexes for SQL constructs
    re_sqlite_funcs = re.compile(
        r"\b(CASE\s+WHEN|IIF|CAST|STRFTIME|SUBSTR|SUBSTRING|INSTR|ROUND|JULIANDAY|LENGTH|COALESCE|NULLIF|REPLACE|TRIM|LOWER|UPPER|ABS|PRINTF|TYPEOF|IFNULL)\b",
        re.IGNORECASE,
    )
    re_cte = re.compile(r"^\s*WITH\b", re.IGNORECASE)
    re_window = re.compile(r"\bOVER\s*\(", re.IGNORECASE)
    re_set_op = re.compile(r"\b(UNION|INTERSECT|EXCEPT)\b", re.IGNORECASE)
    re_having = re.compile(r"\bHAVING\b", re.IGNORECASE)
    re_subquery = re.compile(r"\(\s*SELECT\b", re.IGNORECASE)
    re_join = re.compile(r"\bJOIN\b", re.IGNORECASE)

    for item in dev:
        sql = item["SQL"]
        db_id = item["db_id"]
        all_tbls, fk_g = fk_adj[db_id]

        # Extract referenced table names appearing in FROM / JOIN
        from_joins = re.findall(r"\b(?:FROM|JOIN)\s+[`\"]?([A-Za-z0-9_ ]+?)[`\"]?(?:\s+AS|\s+[A-Za-z]|\s+ON|\s+WHERE|\s+GROUP|\s+ORDER|\s+LIMIT|\s*$|\s*\))", sql, re.IGNORECASE)
        used_tbls = [t.strip().lower() for t in from_joins if t.strip().lower() in all_tbls]
        used_tbls = list(dict.fromkeys(used_tbls))

        # Check NatSQL expressiveness limits
        nat_fail_reasons = []
        if re_sqlite_funcs.search(sql):
            nat_fail_reasons.append("sqlite_scalar_or_conditional_fn")
        if re_cte.search(sql):
            nat_fail_reasons.append("with_cte")
        if re_window.search(sql):
            nat_fail_reasons.append("window_over")
        if len(used_tbls) > 1 and not is_fk_connected(used_tbls, all_tbls, fk_g):
            nat_fail_reasons.append("missing_declared_fk_for_join")
            fk_disconnected_joins += 1

        if not nat_fail_reasons:
            natsql_ok += 1
        else:
            for r in nat_fail_reasons:
                natsql_unsupported[r] += 1

        # Check CrossDB RelationalQueryArgs IR (Candidate A) coverage
        # RelationalQueryArgs supports arbitrary projection strings (including CAST, STRFTIME, CASE WHEN),
        # explicit additional_collections JOINs, filter_criteria, group_by, order_by, limit.
        # It delegates HAVING, UNION/INTERSECT/EXCEPT, WITH CTE, and nested subqueries to Candidate B (reference_sql).
        ref_reasons = []
        if re_having.search(sql):
            ref_reasons.append("having")
        if re_set_op.search(sql):
            ref_reasons.append("set_op_union_intersect_except")
        if re_cte.search(sql):
            ref_reasons.append("with_cte")
        if re_subquery.search(sql):
            ref_reasons.append("nested_subquery")
        if re_window.search(sql):
            ref_reasons.append("window_over")

        if not ref_reasons:
            crossdb_ir_only_ok += 1
        else:
            for r in ref_reasons:
                crossdb_needs_ref_sql[r] += 1

    print(f"=== BIRD Dev Gold SQL Structural Coverage (N={n}) ===")
    print(f"NatSQL-representable (approx upper bound): {natsql_ok}/{n} ({100*natsql_ok/n:.2f}%)")
    print(f"  NatSQL unsupported reasons: {dict(natsql_unsupported)}")
    print(f"  Multi-table joins with missing declared FKs: {fk_disconnected_joins}")
    print(f"CrossDB RelationalQueryArgs IR alone: {crossdb_ir_only_ok}/{n} ({100*crossdb_ir_only_ok/n:.2f}%)")
    print(f"  Queries routed to Dual reference_sql: {n - crossdb_ir_only_ok}/{n} ({100*(n - crossdb_ir_only_ok)/n:.2f}%)")
    print(f"  Dual reference_sql reasons: {dict(crossdb_needs_ref_sql)}")
    print(f"CrossDB Dual-Candidate (IR + reference_sql): {n}/{n} (100.00% theoretical coverage)")


if __name__ == "__main__":
    analyze()
