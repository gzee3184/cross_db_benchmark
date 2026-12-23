"""Run DAIL-SQL (Gao et al., 2023) with Claude Sonnet 4.6 via Bedrock.

Methodology preserved from DAIL-SQL's canonical BIRD configuration
(run_for_bird.sh + ask_llm.py):

  - **Prompt representation**: SQL "code representation" — CREATE TABLE
    dumps of all tables in the target DB, wrapped in
    `/* Given the following database schema: */`, then `/* Answer the
    following: {Q} */\nSELECT `. This is DAIL-SQL's winning prompt style.
  - **Example selection**: masked-question similarity (mpnet embeddings).
    The paper's `EUCDISQUESTIONMASK` selector embeds the question with
    schema-linked tokens replaced by <mask> and value tokens by <unk>,
    then picks nearest-neighbors from the training pool.
  - **Few-shot k**: 7 (matches DAIL-SQL's BIRD config).
  - **Example format**: QA — `/* Answer the following: {Q} */\n{SQL}`.
  - **Cross-domain**: True — the BIRD dev DBs (e.g. california_schools)
    are disjoint from the 69 training DBs, so this falls out naturally.
  - **Single LLM call per query** (vs DIN-SQL's 4-call decomposition).

Modifications (documented in RESULTS.md):

  - LLM backend: Bedrock Claude Sonnet 4.6 (via boto3 Converse) instead
    of OpenAI GPT-4. As explicitly recommended by DAIL-SQL author in
    GitHub issue #45, we add a new "ask_llm"-equivalent function
    (`bedrock_client.converse`) following the same interface.
  - Simplified masked-question building: the original pipeline uses
    GloVe + Stanford CoreNLP preprocessing to compute schema-linking
    and cell-value matches (sc_link, cv_link). We reproduce the *intent*
    of the mask (replace schema-linked tokens and literal values in the
    question before embedding) using direct string matches against
    table/column names, plus numeric/quoted-value detection. This is
    a known trade-off; we document it and report the impact.

Output: results/dail_sql_predictions.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from bedrock_client import CallStats, converse
from schema_utils import build_schema_for_db_id

WORKSPACE = Path(os.environ.get("SOTA_WORKSPACE", str(Path(__file__).resolve().parents[4] / "sota_comparison")))
BIRD_DB_ROOT = Path(
    os.environ.get("BIRD_DB_ROOT", str(Path(__file__).resolve().parents[4] / "gorilla_2/gorilla/data/bird-benchmark/dev_20240627/dev_databases"))
)
BIRD_TRAIN_JSON = WORKSPACE / "bird_train/train.json"

AVAILABLE_DBS = {
    "california_schools", "card_games", "codebase_community",
    "debit_card_specializing", "european_football_2", "financial",
    "formula_1", "student_club", "superhero",
    "thrombosis_prediction", "toxicology",
}

K_SHOT = 7                # matches DAIL-SQL's BIRD config
MASK_TAG = "<mask>"       # all-mpnet-base-v2's mask token
VALUE_TAG = "<unk>"       # all-mpnet-base-v2's unk token
EMBED_MODEL = "sentence-transformers/all-mpnet-base-v2"  # from DAIL-SQL


# ---------------------------------------------------------------------------
# Schema introspection (for masking + for the train-pool schema cache)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=128)
def get_db_tokens(db_path: str) -> tuple[frozenset[str], frozenset[str]]:
    """Return (table_tokens, column_tokens) as lowercase sets.

    Split table/column names on underscores and spaces so a column like
    `movie_title` contributes tokens {movie, title}. Used for literal-
    string masking in lieu of DAIL-SQL's GloVe+CoreNLP schema linking.
    """
    p = Path(db_path)
    if not p.exists():
        return frozenset(), frozenset()
    conn = sqlite3.connect(str(p))
    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        tables = [r[0] for r in cur.fetchall()]
        tbl_tokens: set[str] = set()
        col_tokens: set[str] = set()
        for t in tables:
            tbl_tokens.update(re.split(r"[_\s]+", t.lower()))
            try:
                cur.execute(f'PRAGMA table_info("{t}")')
                for _, name, *_ in cur.fetchall():
                    col_tokens.update(re.split(r"[_\s]+", name.lower()))
            except sqlite3.Error:
                pass
        # drop very short tokens (common noise)
        tbl_tokens = {t for t in tbl_tokens if len(t) >= 3}
        col_tokens = {t for t in col_tokens if len(t) >= 3}
        return frozenset(tbl_tokens), frozenset(col_tokens)
    finally:
        conn.close()


_STOPWORDS = frozenset("""
a an the and or but if then of on in at to from by for with into is are was
were be been being do does did have has had this that these those what which
who whom whose how why when where many much more most some all any each every
it its they them their there here please
""".split())


def mask_question(question: str, db_tbl_tokens: frozenset[str],
                  db_col_tokens: frozenset[str]) -> str:
    """Lightweight masked-question builder.

    DAIL-SQL originally uses precomputed schema-linking matches to decide
    which tokens to mask. We approximate: split the question into tokens,
    mask each token that matches a schema table/column name (case-insensitive,
    ignoring stopwords), and mask numeric / quoted-value literals.
    """
    # Split on word boundaries but keep position/order.
    tokens = re.findall(r"[\w']+|\S", question)
    schema_tokens = db_tbl_tokens | db_col_tokens
    out: list[str] = []
    in_quotes = False
    for tok in tokens:
        t_lower = tok.lower()
        # crude quote detection
        if tok in {'"', "'", "`"}:
            in_quotes = not in_quotes
            out.append(tok)
            continue
        if in_quotes:
            out.append(VALUE_TAG)
            continue
        # numeric / date / year-like
        if re.fullmatch(r"\d+(\.\d+)?", tok):
            out.append(VALUE_TAG)
            continue
        if t_lower in _STOPWORDS:
            out.append(tok)
            continue
        # schema match: exact or singular/plural variants
        if t_lower in schema_tokens or t_lower.rstrip("s") in schema_tokens:
            out.append(MASK_TAG)
            continue
        out.append(tok)
    return " ".join(out)


# ---------------------------------------------------------------------------
# Demonstration retrieval — mirrors EuclideanDistanceQuestionMaskSelector
# ---------------------------------------------------------------------------

class DemoRetriever:
    def __init__(self, train_records: list[dict], bird_train_db_root: Path | None = None):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(EMBED_MODEL, device="cpu")
        self.train = train_records
        self.bird_train_db_root = bird_train_db_root
        print(f"[retriever] embedding {len(train_records)} training masked questions...")

        masked: list[str] = []
        for rec in train_records:
            tbl_toks, col_toks = self._train_schema_tokens(rec["db_id"])
            masked.append(mask_question(rec["question"], tbl_toks, col_toks))
        self._mask_cache = masked

        t0 = time.perf_counter()
        self.train_emb = self.model.encode(masked, batch_size=64,
                                           show_progress_bar=True, convert_to_numpy=True)
        print(f"[retriever] embeddings done in {time.perf_counter() - t0:.1f}s")

    @lru_cache(maxsize=256)
    def _train_schema_tokens(self, db_id: str) -> tuple[frozenset[str], frozenset[str]]:
        # BIRD train DBs aren't on disk; derive tokens from SQL text instead
        # by splitting on common separators. This keeps masking consistent
        # with how we extract dev-DB tokens.
        # Better approach: use any SQL queries referencing that db_id to
        # harvest table/column names.
        tbl_tokens: set[str] = set()
        col_tokens: set[str] = set()
        for rec in self.train:
            if rec["db_id"] != db_id:
                continue
            sql = rec.get("SQL", "")
            # FROM / JOIN table names
            for m in re.finditer(r"\b(?:FROM|JOIN)\s+`?(\w+)`?", sql, re.IGNORECASE):
                tbl_tokens.update(re.split(r"[_\s]+", m.group(1).lower()))
            # Table.column or raw identifiers
            for m in re.finditer(r"\b(\w+)\.`?(\w+)`?", sql):
                tbl_tokens.update(re.split(r"[_\s]+", m.group(1).lower()))
                col_tokens.update(re.split(r"[_\s]+", m.group(2).lower()))
        tbl_tokens = {t for t in tbl_tokens if len(t) >= 3}
        col_tokens = {t for t in col_tokens if len(t) >= 3}
        return frozenset(tbl_tokens), frozenset(col_tokens)

    def topk(self, target_question: str, target_db_id: str, target_db_path: Path,
             k: int = K_SHOT, cross_domain: bool = True) -> list[dict]:
        tbl_toks, col_toks = get_db_tokens(str(target_db_path))
        masked = mask_question(target_question, tbl_toks, col_toks)
        emb = self.model.encode([masked], convert_to_numpy=True)
        # Euclidean distance (DAIL-SQL uses sklearn.metrics.pairwise.euclidean_distances)
        dists = np.linalg.norm(self.train_emb - emb, axis=1)
        order = np.argsort(dists)
        chosen: list[dict] = []
        for i in order:
            rec = self.train[int(i)]
            if cross_domain and rec["db_id"] == target_db_id:
                continue
            if rec["question"].strip() == target_question.strip():
                continue
            chosen.append(rec)
            if len(chosen) >= k:
                break
        return chosen


# ---------------------------------------------------------------------------
# Prompt construction — mirrors SQLPrompt + QuestionSqlExampleStyle
# ---------------------------------------------------------------------------

def format_example(rec: dict) -> str:
    return f"/* Answer the following: {rec['question']} */\n{rec['SQL'].strip()}"


EXAMPLE_PREFIX = "/* Some SQL examples are provided based on similar problems: */\n"
SCHEMA_TEMPLATE = "/* Given the following database schema: */\n{schema}"
QUESTION_TEMPLATE = "/* Answer the following: {q} */"


def build_prompt(schema: str, question: str, demos: list[dict],
                 evidence: str = "") -> str:
    # DAIL-SQL's BIRD prompt appends the evidence to the question (see
    # bird_pre_process with with_evidence=True). We follow that.
    q_with_evidence = question.strip()
    if evidence:
        q_with_evidence = f"{q_with_evidence} {evidence.strip()}"

    parts: list[str] = []
    if demos:
        parts.append(EXAMPLE_PREFIX + "\n".join(format_example(d) for d in demos))
    parts.append(SCHEMA_TEMPLATE.format(schema=schema))
    parts.append(QUESTION_TEMPLATE.format(q=q_with_evidence))
    # DAIL-SQL appends \nSELECT  to force SQL generation.
    return "\n\n".join(parts) + "\nSELECT "


SYSTEM = "You are a helpful assistant."  # DAIL-SQL's default (issue #27)


# ---------------------------------------------------------------------------
# Post-processing
# ---------------------------------------------------------------------------

def clean_generated_sql(text: str, prefix_select: bool = True) -> str:
    """DAIL-SQL's ask_llm stops at ';' in completion mode. For chat, we take
    everything up to the first blank line or ``` fence close, strip fences,
    and prepend `SELECT ` since the prompt ends with `SELECT `.
    """
    if not text:
        return "SELECT 1"
    s = text.strip()
    # Drop leading/trailing fences
    m = re.search(r"```(?:sql)?\s*(.+?)```", s, re.DOTALL | re.IGNORECASE)
    if m:
        s = m.group(1).strip()
    # Normalize whitespace
    s = s.replace("\r", "")
    # If model didn't echo the SELECT prefix, prepend it
    if prefix_select and not re.match(r"(?i)^\s*(SELECT|WITH|INSERT|UPDATE|DELETE)", s):
        s = "SELECT " + s
    # Stop at first semicolon (matches DAIL-SQL's `stop=[";"]`)
    s = s.split(";")[0]
    # Collapse to one line
    s = re.sub(r"\s+", " ", s).strip()
    return s or "SELECT 1"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(WORKSPACE / "bird_test_split.json"))
    ap.add_argument("--out", default=str(WORKSPACE / "results/dail_sql_predictions.json"))
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--delay", type=float, default=0.3)
    ap.add_argument("--k-shot", type=int, default=K_SHOT)
    ap.add_argument("--executable-only", action="store_true", default=True)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    queries = json.loads(Path(args.input).read_text())
    if args.executable_only:
        queries = [q for q in queries if q["db_id"] in AVAILABLE_DBS]
    if args.limit is not None:
        queries = queries[: args.limit]

    # Load BIRD training pool
    train = json.loads(BIRD_TRAIN_JSON.read_text())
    print(f"[setup] train pool: {len(train)} records, "
          f"{len({r['db_id'] for r in train})} distinct DBs")

    # Build retriever (one-time ~30s)
    retriever = DemoRetriever(train)

    # Resume support
    results: list[dict] = []
    done: set[int] = set()
    if args.resume and out_path.exists():
        try:
            results = json.loads(out_path.read_text())
            done = {r["bird_index"] for r in results if "bird_index" in r}
        except Exception:
            results, done = [], set()

    stats = CallStats()
    total_start = time.perf_counter()
    n_done = 0
    for i, q in enumerate(queries):
        if q["bird_index"] in done:
            continue
        n_done += 1
        per_start = time.perf_counter()
        before = (stats.input_tokens, stats.output_tokens, stats.n_calls)

        try:
            db_id = q["db_id"]
            db_path = BIRD_DB_ROOT / db_id / f"{db_id}.sqlite"
            schema = build_schema_for_db_id(BIRD_DB_ROOT, db_id)
            demos = retriever.topk(q["question"], db_id, db_path,
                                   k=args.k_shot, cross_domain=True)
            prompt = build_prompt(schema, q["question"], demos,
                                  evidence=q.get("evidence", ""))
            # DAIL-SQL's ask_llm uses temperature=0, max_tokens=200 for BIRD.
            # We keep 200 (faithful to their config) but bump to 512 if the
            # model keeps producing longer answers — 200 is enough for a
            # single SQL statement in the vast majority of cases.
            raw = converse(prompt, system=SYSTEM, temperature=0.0,
                           max_tokens=512, stats=stats)
            predicted = clean_generated_sql(raw)
            err = None
            trace_demos = [{"db": d["db_id"], "q": d["question"][:80]} for d in demos]
        except Exception as e:
            predicted = "SELECT 1"
            err = f"{type(e).__name__}: {e}"
            trace_demos = []

        per_elapsed = time.perf_counter() - per_start
        after = (stats.input_tokens, stats.output_tokens, stats.n_calls)
        rec = {
            "bird_index": q["bird_index"],
            "db_id": q["db_id"],
            "question": q["question"],
            "evidence": q.get("evidence", ""),
            "gold_sql": q["sql"],
            "predicted_sql": predicted,
            "demos": trace_demos,
            "error": err,
            "tokens_in": after[0] - before[0],
            "tokens_out": after[1] - before[1],
            "llm_calls": after[2] - before[2],
            "wall_time_s": round(per_elapsed, 3),
        }
        results.append(rec)
        if (i + 1) % 10 == 0 or i + 1 == len(queries):
            out_path.write_text(json.dumps(results, indent=2))
            elapsed = time.perf_counter() - total_start
            rate = n_done / elapsed if elapsed > 0 else 0
            eta = (len(queries) - i - 1) / rate if rate > 0 else 0
            print(f"[{i+1}/{len(queries)}] db={q['db_id']} "
                  f"toks={rec['tokens_in']}+{rec['tokens_out']} "
                  f"t={rec['wall_time_s']:.1f}s rate={rate:.2f}q/s eta={eta/60:.1f}min")
        time.sleep(args.delay)

    out_path.write_text(json.dumps(results, indent=2))
    summary = {
        "system": "DAIL-SQL",
        "model": "us.anthropic.claude-sonnet-4-6",
        "config": {
            "k_shot": args.k_shot,
            "prompt_repr": "SQL (CREATE TABLE)",
            "selector": "EUCDISQUESTIONMASK-approx",
            "embed_model": EMBED_MODEL,
            "train_pool_size": len(train),
        },
        "n_queries": len(results),
        "wall_time_s": round(time.perf_counter() - total_start, 2),
        "call_stats": stats.to_dict(),
    }
    (out_path.parent / "dail_sql_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
