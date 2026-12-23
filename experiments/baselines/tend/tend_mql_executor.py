"""tend_mql_executor.py — Execution and evaluation harness for TEND MQL baselines.

Self-contained module providing:
1. TendV2Executor: executes MQL against local MongoDB on port 27117 (tend_v2_<db_id>)
2. Official tend_metrics: EXC/EXF1 and outcome bucketing
3. Live schema builder: introspects collections in real-time
4. LLMClient: calls local SGLang Qwen3.6-27B-FP8 at http://localhost:30001/v1
"""
from __future__ import annotations

import ast
import json
import os
import re
import signal
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pymongo

TEND_EVAL_DIR = Path(os.environ.get("TEND_EVAL_DIR", str(Path(__file__).resolve().parents[4] / "path_b_benchmark_search/gorilla/eval/tend_v2_ours")))
if str(TEND_EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(TEND_EVAL_DIR))

import tend_metrics

MONGO_PORT = 27117
MONGO_DB_PREFIX = "tend_v2_"
DEFAULT_BASE_URL = "http://localhost:30001/v1"
DEFAULT_MODEL = "Qwen/Qwen3.6-27B-FP8"
TEND_DATA_PATH = Path(os.environ.get("TEND_DATA_PATH", str(Path(__file__).resolve().parents[4] / "path_b_benchmark_search/tend_new_src/release_download/TEND/TEND.json")))


class TendV2Executor:
    """Execute MQL against TEND v2 databases (tend_v2_<db_id>) in real MongoDB."""

    def __init__(self, port: int = MONGO_PORT, keep_id: bool = True):
        self.client = pymongo.MongoClient(
            "localhost",
            port,
            serverSelectionTimeoutMS=5000,
            socketTimeoutMS=35000,
            connectTimeoutMS=10000,
        )
        self.keep_id = keep_id

    def run(self, db_id: str, mql_string: str, timeout_sec: int = 30) -> tuple[Optional[list[dict[str, Any]]], Optional[str]]:
        def handler(signum, frame):
            raise TimeoutError("Query timed out")

        try:
            old = signal.signal(signal.SIGALRM, handler)
            signal.alarm(timeout_sec)
            try:
                result = self._exec(db_id, mql_string)
                return self._clean(result), None
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, old)
        except Exception as e:
            return None, str(e)

    def _exec(self, db_id: str, mql: str) -> list[Any]:
        db = self.client[f"{MONGO_DB_PREFIX}{db_id}"]
        mql = mql.strip().rstrip(";")
        match = re.match(r"db\.(\w+)\.(find|findOne|aggregate)\s*\(", mql)
        if not match:
            raise ValueError(f"Cannot parse: {mql[:80]}")
        coll = db[match.group(1)]
        method = match.group(2)
        args_str = self._extract_args(mql, rf"\.{method}")
        pp = self._preprocess(args_str)

        if method == "aggregate":
            pipeline = self._parse(pp)
            if not isinstance(pipeline, list):
                raise ValueError(f"Pipeline must be list, got {type(pipeline)}")
            return list(coll.aggregate(pipeline))
        parts = self._split(pp)
        q = self._parse(parts[0]) if parts and parts[0].strip() else {}
        proj = self._parse(parts[1]) if len(parts) > 1 and parts[1].strip() else None
        if method == "findOne":
            r = coll.find_one(q or {}, proj)
            return [r] if r else []
        cursor = coll.find(q or {}, proj)
        rem = mql[mql.find(")", mql.find(f".{method}(")) + 1 :]
        if re.search(r"\.sort\s*\(", rem):
            spec = self._parse(self._preprocess(self._extract_args(rem, r"\.sort")))
            if isinstance(spec, dict):
                cursor = cursor.sort(list(spec.items()))
        lm = re.search(r"\.limit\s*\(\s*(\d+)\s*\)", rem)
        if lm:
            cursor = cursor.limit(int(lm.group(1)))
        return list(cursor)

    def _preprocess(self, s: str) -> str:
        s = re.sub(r"\)\s*\.(toArray|pretty)\s*\(\s*\)", ")", s)
        s = re.sub(r"(?:new\s+Date|ISODate)\s*\(\s*[\"']([^\"']*?)[\"']\s*\)", r'{"$date": "\1"}', s)
        s = s.replace("true", "True").replace("false", "False").replace("null", "None")
        return s

    def _parse(self, s: str) -> Any:
        s = s.strip()
        if not s:
            return None
        sj = self._to_json(s)
        try:
            return self._dates(json.loads(sj))
        except json.JSONDecodeError:
            return self._dates(ast.literal_eval(s))

    def _to_json(self, s: str) -> str:
        r, dq, sq = [], False, False
        for c in s:
            if c == '"' and not sq:
                dq = not dq
                r.append(c)
            elif c == "'" and not dq:
                sq = not sq
                r.append('"')
            else:
                r.append(c)
        s = "".join(r)
        parts = re.split(r'("(?:[^"\\]|\\.)*")', s)
        out = []
        for i, part in enumerate(parts):
            if i % 2 == 1:
                out.append(part)
                continue
            part = re.sub(r"\bTrue\b", "true", part)
            part = re.sub(r"\bFalse\b", "false", part)
            part = re.sub(r"\bNone\b", "null", part)
            part = re.sub(r'(?<!["\w])([\$a-zA-Z_][\$\w.]*)\s*:', r'"\1":', part)
            out.append(part)
        s = "".join(out)
        return re.sub(r",\s*([}\]])", r"\1", s)

    def _dates(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            if "$date" in obj:
                try:
                    return datetime.fromisoformat(obj["$date"].replace("Z", "+00:00"))
                except Exception:
                    return obj["$date"]
            return {k: self._dates(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._dates(v) for v in obj]
        return obj

    def _extract_args(self, mql: str, pat: str) -> str:
        m = re.search(pat + r"\s*\(", mql)
        if not m:
            return ""
        start, depth, i = m.end(), 1, m.end()
        while i < len(mql) and depth > 0:
            if mql[i] == "(":
                depth += 1
            elif mql[i] == ")":
                depth -= 1
            i += 1
        return mql[start : i - 1]

    def _split(self, s: str) -> list[str]:
        depth, parts, cur = 0, [], []
        for c in s:
            if c in ("{", "[", "("):
                depth += 1
                cur.append(c)
            elif c in ("}", "]", ")"):
                depth -= 1
                cur.append(c)
            elif c == "," and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
            else:
                cur.append(c)
        if cur:
            parts.append("".join(cur).strip())
        return parts

    def _clean(self, results: list[Any]) -> list[Any]:
        if not results:
            return []
        out = []
        for doc in results:
            if not isinstance(doc, dict):
                out.append(doc)
                continue
            out.append({k: self._ser(v) for k, v in doc.items() if self.keep_id or k != "_id"})
        return out

    def _ser(self, v: Any) -> Any:
        if isinstance(v, datetime):
            return v.isoformat()
        if isinstance(v, dict):
            return {k: self._ser(x) for k, x in v.items()}
        if isinstance(v, list):
            return [self._ser(x) for x in v]
        if isinstance(v, float):
            return round(v, 6)
        return v


def introspect_db_schema(client: pymongo.MongoClient, db_id: str, sample_docs: int = 5) -> dict[str, Any]:
    """Extract schema descriptions for all collections in tend_v2_<db_id>."""
    db = client[f"{MONGO_DB_PREFIX}{db_id}"]
    coll_names = sorted(db.list_collection_names())
    schema_by_coll = {}

    for cname in coll_names:
        coll = db[cname]
        try:
            docs = list(coll.find({}).limit(sample_docs))
        except Exception:
            docs = []

        fields = {}
        dyn_keys = []
        for doc in docs:
            _walk_fields(doc, "", fields, dyn_keys)

        schema_by_coll[cname] = {
            "fields": fields,
            "dynamic_keys": sorted(set(dyn_keys))[:10],
            "doc_count": len(docs),
        }

    return schema_by_coll


def _walk_fields(val: Any, prefix: str, fields: dict[str, str], dyn_keys: list[str], depth: int = 0):
    if depth > 10:
        return
    if isinstance(val, dict):
        keys = list(val.keys())
        # Check dynamic keys
        is_dyn = any(" " in k or k.isupper() for k in keys) or any(prefix.endswith(s) for s in ["_by_category", "_by_month", "_by_frequency"])
        if is_dyn and prefix:
            dyn_keys.append(prefix)
            fields[f"{prefix}.<key>"] = "dynamic_map"
            for v in list(val.values())[:1]:
                _walk_fields(v, f"{prefix}.<key>", fields, dyn_keys, depth + 1)
            return
        for k, v in val.items():
            curr = f"{prefix}.{k}" if prefix else str(k)
            _walk_fields(v, curr, fields, dyn_keys, depth + 1)
    elif isinstance(val, list):
        if prefix:
            fields[prefix] = "array"
        for item in val[:2]:
            _walk_fields(item, prefix, fields, dyn_keys, depth + 1)
    else:
        if prefix:
            fields[prefix] = type(val).__name__


class LLMClient:
    """Lightweight client for local SGLang OpenAI-compatible server."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, model: str = DEFAULT_MODEL, timeout_s: float = 120.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s

    def generate(self, prompt: str, system: Optional[str] = None, temperature: float = 0.0, max_tokens: int = 1500) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})

        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            elapsed = time.time() - t0
            usage = raw.get("usage", {})
            choice = raw["choices"][0]
            msg = choice.get("message", {})
            text = msg.get("content") or msg.get("reasoning_content") or ""
            return {
                "text": str(text),
                "latency_s": elapsed,
                "tokens_in": usage.get("prompt_tokens", 0),
                "tokens_out": usage.get("completion_tokens", 0),
                "total_tokens": usage.get("total_tokens", 0),
                "error": None,
            }
        except Exception as e:
            elapsed = time.time() - t0
            return {
                "text": "",
                "latency_s": elapsed,
                "tokens_in": 0,
                "tokens_out": 0,
                "total_tokens": 0,
                "error": str(e),
            }


def clean_mql_prediction(text: str, default_coll: str = "") -> str:
    """Extract a single db.<collection>.aggregate([...]) or find from LLM response."""
    if not text:
        return f"db.{default_coll}.aggregate([])" if default_coll else ""

    code_match = re.search(r"```(?:javascript|json|mql|mongo)?\s*(.+?)```", text, re.DOTALL | re.IGNORECASE)
    candidate = code_match.group(1).strip() if code_match else text.strip()

    # If candidate contains db.<coll>.aggregate(...)
    m = re.search(r"(db\.\w+\.(?:aggregate|find)\s*\(.*?\))(?:\s*;|\s*$|\n\n)", candidate, re.DOTALL)
    if m:
        return m.group(1).strip()

    m2 = re.search(r"(db\.\w+\.(?:aggregate|find)\s*\(.+)", candidate, re.DOTALL)
    if m2:
        return m2.group(1).strip().rstrip(";")

    # If it starts with aggregate(...)
    if candidate.startswith("aggregate"):
        return f"db.{default_coll}.{candidate}".rstrip(";")

    # If it is an array [...]
    if candidate.startswith("["):
        return f"db.{default_coll}.aggregate({candidate})".rstrip(";")

    return candidate.strip().rstrip(";")


def load_tend_dataset() -> list[dict[str, Any]]:
    """Load canonical TEND.json (1,210 queries)."""
    with open(TEND_DATA_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)

    queries = []
    for entry in raw:
        mql = entry["MQL"].strip().rstrip(";")
        m = re.search(r"db\.(\w+)\.(find|aggregate)", mql)
        coll_name = m.group(1) if m else "unknown"
        queries.append({
            "record_id": entry["record_id"],
            "db_id": entry["db_id"],
            "question": entry["NLQ"],
            "colloquial_question": entry.get("NLQ_colloquial", entry["NLQ"]),
            "collection_name": coll_name,
            "gold_mql": mql,
        })
    return queries
