"""End-to-end multi-candidate generation, arbitration, and refinement pipeline."""

import time
from typing import Any, Dict, List, Optional, Tuple, Union

from crossdb.core.client import LLMClient
from crossdb.core.ir import DocumentQueryArgs, RelationalQueryArgs
from crossdb.core.refine_gate import RefinementGate
from crossdb.backends.sqlite.compiler import SQLiteCompiler
from crossdb.backends.sqlite.executor import SQLiteExecutor
from crossdb.backends.mongodb.compiler import MongoCompiler
from crossdb.backends.mongodb.executor import MongoExecutor


# Relational Tool Definition for Branch A (Structured IR - v2)
RELATIONAL_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "execute_relational_query",
        "description": "Execute a structured relational query compiled to SQLite.",
        "parameters": {
            "type": "object",
            "properties": {
                "collection_name": {
                    "type": "string",
                    "description": "Primary table name (e.g., 'customers')",
                },
                "projection": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Columns to select (e.g., ['T1.id', 'T2.name'])",
                },
                "additional_collections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "collection_name": {"type": "string"},
                            "join_type": {"type": "string", "enum": ["INNER", "LEFT", "RIGHT"]},
                            "join_condition": {"type": "string"},
                        },
                        "required": ["collection_name", "join_condition"],
                    },
                    "description": "Joined tables and join conditions",
                },
                "filter_criteria": {
                    "type": "object",
                    "description": "Column filter conditions (e.g., {'T1.status': 'active'})",
                },
                "order_by": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "column": {"type": "string"},
                            "direction": {"type": "string", "enum": ["ASC", "DESC"]},
                        },
                        "required": ["column"],
                    },
                    "description": "Sort ordering",
                },
                "limit": {"type": "integer", "description": "Maximum rows to return"},
                "distinct": {"type": "boolean", "description": "Whether to return distinct rows"},
                "reference_sql": {
                    "type": "string",
                    "description": "Optional direct reference SQLite SQL query for dual-execution arbitration",
                },
            },
            "required": ["collection_name", "projection"],
        },
    },
}

# Qwen3-Coder Tuned Tool Definition (v2_qwen) - Exact schema used for canonical BIRD benchmark numbers
RELATIONAL_TOOL_SPEC_V2_QWEN = {
    "type": "function",
    "function": {
        "name": "execute_relational_query",
        "description": "Execute a SQLite SQL query with dual-candidate arbitration.",
        "parameters": {
            "type": "object",
            "properties": {
                "sql_query": {
                    "type": "string",
                    "description": (
                        "Primary executable SQLite SELECT statement that answers the user's question. "
                        "Output valid SQL only, using exact table and column identifiers from the schema."
                    ),
                },
                "reference_sql": {
                    "type": "string",
                    "description": (
                        "Alternative candidate SQLite SELECT statement for cross-execution arbitration. "
                        "Must be an executable SQLite query answering the user's question."
                    ),
                },
            },
            "required": ["sql_query", "reference_sql"],
        },
    },
}

# Document Tool Definition for Branch A
DOCUMENT_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "execute_document_query",
        "description": "Execute a structured document query compiled to MongoDB aggregation pipeline.",
        "parameters": {
            "type": "object",
            "properties": {
                "collection_name": {
                    "type": "string",
                    "description": "Target collection name",
                },
                "match_criteria": {
                    "type": "object",
                    "description": "Initial $match filter criteria",
                },
                "pipeline_stages": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Sequential aggregation pipeline stages ($unwind, $lookup, $group)",
                },
                "projection": {
                    "type": "object",
                    "description": "$project stage specifications",
                },
                "limit": {"type": "integer", "description": "Maximum documents to return"},
            },
            "required": ["collection_name"],
        },
    },
}


class DualCandidatePipeline:
    """Orchestrates dual-candidate generation, cross-execution, and gated refinement."""

    def __init__(
        self,
        client: Optional[LLMClient] = None,
        refine_gate: Optional[RefinementGate] = None,
        tool_schema: str = "v2_qwen",
        # Ablation flags:
        no_ir: bool = False,
        no_refine: bool = False,
        ungated: bool = False,
        max_refine_rounds: int = 2,
    ):
        """Initialize the pipeline with clients and ablation settings."""
        self.client = client or LLMClient()
        self.refine_gate = refine_gate or RefinementGate(enabled=not ungated)
        self.tool_schema = tool_schema
        self.no_ir = no_ir
        self.no_refine = no_refine
        self.ungated = ungated
        self.max_refine_rounds = max_refine_rounds

        self.sqlite_compiler = SQLiteCompiler()
        self.mongo_compiler = MongoCompiler()

    def _build_relational_prompt(
        self,
        question: str,
        evidence: str,
        table_schemas: Dict[str, List[str]],
        join_hints: Optional[List[str]] = None,
    ) -> str:
        """Construct the prompt for relational Text-to-SQL generation."""
        schema_lines = []
        for t_name, cols in table_schemas.items():
            schema_lines.append(f"Table {t_name} (\n  " + ",\n  ".join(cols) + "\n)")

        hint_block = f"\nEvidence: {evidence}" if evidence else ""
        join_block = ""
        if join_hints:
            join_block = "\nCandidate Join Paths:\n" + "\n".join(f"- {h}" for h in join_hints)

        return (
            f"You are an expert SQL engineer. Given the database schema and question, "
            f"write a valid SQLite SQL query to answer the user's request.\n\n"
            f"Database Schema:\n" + "\n\n".join(schema_lines) +
            hint_block + join_block +
            f"\n\nQuestion: {question}\n\n"
            f"Generate the exact SQL query required. If tool calling is available, call execute_relational_query."
        )

    def _build_document_prompt(
        self,
        question: str,
        collection_name: str,
        schema_info: Optional[Dict[str, Any]] = None,
        candidate_schemas: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> str:
        """Construct the prompt for document Text-to-MQL generation."""
        import re as _re
        q_words = set(_re.findall(r"[a-z0-9]{3,}", question.lower()))

        def _format_coll_schema(cname: str, s_info: Optional[Dict[str, Any]], max_fields: int) -> str:
            if not s_info or "fields" not in s_info:
                return f"Collection: '{cname}'"
            all_fields = [
                (f, t) for f, t in s_info["fields"].items()
                if not f.startswith("_provenance")
            ]
            rel = [(f, t) for f, t in all_fields if any(w in f.lower() for w in q_words)]
            rest = [(f, t) for f, t in sorted(all_fields) if (f, t) not in rel]
            ordered = (rel + rest)[:max_fields]
            lines = [f"Collection '{cname}':"] + [f"  {f}: {t}" for f, t in ordered]
            dyn_keys = s_info.get("dynamic_keys", [])
            if dyn_keys:
                lines.append(
                    "  Dynamic map fields (use $objectToArray and $unwind to iterate keys/values): "
                    + ", ".join(dyn_keys)
                )
            return "\n".join(lines)

        if candidate_schemas and len(candidate_schemas) > 1:
            per_coll = max(35, 110 // len(candidate_schemas))
            blocks = [_format_coll_schema(c, s, per_coll) for c, s in candidate_schemas.items()]
            schema_desc = "\nCandidate Collections & Schemas:\n" + "\n\n".join(blocks)
            target_instr = (
                f"Select the most appropriate collection from [{', '.join(candidate_schemas.keys())}] "
                f"and write a valid MongoDB aggregation pipeline to answer the question.\n"
                f"Return ONLY `db.<collection>.aggregate([...])` inside a ```javascript ... ``` block "
                f"or call execute_document_query with the chosen collection_name."
            )
        else:
            schema_desc = "\n" + _format_coll_schema(collection_name, schema_info, 80)
            target_instr = (
                f"Write a valid MongoDB aggregation pipeline for collection '{collection_name}' to answer the question.\n"
                f"Return ONLY a valid JSON array of aggregation pipeline stages inside ```json ... ``` "
                f"or call execute_document_query."
            )

        return (
            f"You are an expert MongoDB engineer.\n"
            f"{schema_desc}\n\n"
            f"Question: {question}\n\n"
            f"{target_instr}"
        )

    def run_relational(
        self,
        db_path: Any,
        question: str,
        evidence: str,
        table_schemas: Dict[str, List[str]],
        executor: SQLiteExecutor,
        join_hints: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Execute the full relational pipeline for a BIRD question.

        Returns:
            Dictionary with 'final_sql', 'rows', 'branch_used', 'latency_s', 'rounds'.
        """
        t0 = time.time()
        prompt = self._build_relational_prompt(question, evidence, table_schemas, join_hints)

        cand_a_sql = None
        cand_b_sql = None

        # Candidate Generation (omitted if --no-ir)
        if not self.no_ir:
            tool_to_use = (
                RELATIONAL_TOOL_SPEC_V2_QWEN
                if self.tool_schema == "v2_qwen"
                else RELATIONAL_TOOL_SPEC
            )
            tool_call = self.client.generate_tool_call(
                prompt=prompt,
                tools=[tool_to_use],
                system_prompt="You are a precise relational intermediate representation compiler.",
            )
            if tool_call:
                if self.tool_schema == "v2_qwen":
                    # Qwen schema provides both sql_query and reference_sql in one shot
                    cand_a_sql = tool_call.get("sql_query")
                    cand_b_sql = tool_call.get("reference_sql")
                elif "collection_name" in tool_call:
                    try:
                        args = RelationalQueryArgs(**tool_call)
                        cand_a_sql = self.sqlite_compiler.compile(args)
                        cand_b_sql = tool_call.get("reference_sql") or tool_call.get("raw_reference_sql")
                    except Exception:
                        cand_a_sql = None

        # If Branch B not yet populated, run free-text reference query
        if not cand_b_sql and not cand_a_sql:
            ref_resp = self.client.generate(
                prompt=prompt,
                system_prompt="Return only the executable SQLite SQL query inside a ```sql ... ``` block.",
            )
            cand_b_sql = self._clean_sql_block(ref_resp)

        # Primary selection and live execution
        sql_to_run = cand_a_sql or cand_b_sql
        branch = "ir" if cand_a_sql else "direct_sql"

        rows, err = executor.execute(db_path, sql_to_run) if sql_to_run else (None, "No SQL generated")

        # Dual-Execution Arbitration (Module 5: Milestone C policy)
        if cand_a_sql and cand_b_sql and cand_a_sql != cand_b_sql:
            rows_b, err_b = executor.execute(db_path, cand_b_sql)
            # If Branch A errored or returned 0 rows, and Branch B succeeded
            if (err or (rows is not None and len(rows) == 0)) and not err_b and rows_b:
                sql_to_run = cand_b_sql
                rows, err = rows_b, err_b
                branch = "arbitrated_ref"
            elif rows == rows_b and not err:
                branch = "consensus"
            elif not err and not err_b and rows != rows_b:
                # Disagreement policy: prefer reference SQL on disagreement
                sql_to_run = cand_b_sql
                rows, err = rows_b, err_b
                branch = "disagree_ref"

        # Bounded Refinement Loop (Module 6)
        rounds = 0
        if not self.no_refine and sql_to_run:
            while rounds < self.max_refine_rounds:
                should_refine = self.ungated or self.refine_gate.should_refine(rows, err)
                if not should_refine:
                    break

                rounds += 1
                refine_prompt = (
                    f"The previously generated SQL failed during execution:\n"
                    f"Query: {sql_to_run}\n"
                    f"Execution Error: {err or 'Query returned empty result (0 rows)'}\n\n"
                    f"Please fix the SQL query to resolve this error for question: {question}"
                )
                fixed_resp = self.client.generate(prompt=refine_prompt)
                fixed_sql = self._clean_sql_block(fixed_resp)
                if fixed_sql:
                    new_rows, new_err = executor.execute(db_path, fixed_sql)
                    if not new_err:
                        sql_to_run = fixed_sql
                        rows, err = new_rows, new_err
                        branch = f"refined_round_{rounds}"
                        break

        total_latency = time.time() - t0
        return {
            "final_sql": sql_to_run or "",
            "rows": rows,
            "error": err,
            "branch_used": branch,
            "latency_s": round(total_latency, 3),
            "refine_rounds": rounds,
        }

    def run_document(
        self,
        db_name: str,
        collection_name: str,
        question: str,
        schema_info: Optional[Dict[str, Any]],
        executor: MongoExecutor,
        candidate_schemas: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Execute the document pipeline for a TEND question."""
        import re as _re
        t0 = time.time()
        prompt = self._build_document_prompt(
            question, collection_name, schema_info, candidate_schemas=candidate_schemas
        )

        chosen_coll = collection_name
        pipeline = None
        branch = "direct_mql"
        valid_colls = set(candidate_schemas.keys()) if candidate_schemas else {collection_name}

        # Branch A: Document IR (omitted if --no-ir)
        if not self.no_ir:
            tool_call = self.client.generate_tool_call(
                prompt=prompt,
                tools=[DOCUMENT_TOOL_SPEC],
                system_prompt="You are a precise document intermediate representation compiler.",
            )
            if tool_call and ("collection_name" in tool_call or "pipeline_stages" in tool_call):
                try:
                    # Coerce common schema mismatches (e.g. list projection or null limit)
                    norm_call = dict(tool_call)
                    tc_coll = norm_call.get("collection_name")
                    if tc_coll in valid_colls:
                        chosen_coll = tc_coll
                    else:
                        norm_call["collection_name"] = chosen_coll
                    if not isinstance(norm_call.get("projection"), dict):
                        norm_call["projection"] = {}
                    if not isinstance(norm_call.get("match_criteria"), dict):
                        norm_call["match_criteria"] = {}
                    if not isinstance(norm_call.get("pipeline_stages"), list):
                        norm_call["pipeline_stages"] = []
                    args = DocumentQueryArgs(**norm_call)
                    compiled = self.mongo_compiler.compile(args)
                    if compiled:
                        pipeline = compiled
                        branch = "ir"
                except Exception:
                    pipeline = None

        # Fallback / Direct MQL (use 8192 max_tokens so thinking models do not truncate)
        if pipeline is None:
            raw_resp = self.client.generate(prompt=prompt, max_tokens=8192)
            m_coll = _re.search(r"db\.(\w+)\.aggregate\s*\(", raw_resp or "")
            if m_coll and m_coll.group(1) in valid_colls:
                chosen_coll = m_coll.group(1)
            pipeline = self._clean_mql_pipeline(raw_resp)
            branch = "direct_mql"

        docs, err = executor.execute(db_name, chosen_coll, pipeline or []) if pipeline else (None, "No pipeline generated")

        # Refinement loop
        rounds = 0
        if not self.no_refine and pipeline:
            while rounds < self.max_refine_rounds:
                should_refine = self.ungated or (err is not None or (docs is not None and len(docs) == 0))
                if not should_refine:
                    break
                rounds += 1
                fix_prompt = (
                    f"The MongoDB pipeline failed or returned 0 documents:\n"
                    f"Pipeline: {pipeline}\n"
                    f"Error: {err or '0 documents returned'}\n\n"
                    f"Please repair the aggregation pipeline for collection '{chosen_coll}' for: {question}\n"
                    f"Return ONLY a valid JSON array of stages."
                )
                fixed = self._clean_mql_pipeline(self.client.generate(prompt=fix_prompt, max_tokens=8192))
                if fixed:
                    new_docs, new_err = executor.execute(db_name, chosen_coll, fixed)
                    if not new_err:
                        docs, err = new_docs, new_err
                        pipeline = fixed
                        branch = f"refined_round_{rounds}"
                        break

        return {
            "collection": chosen_coll,
            "pipeline": pipeline,
            "docs": docs,
            "error": err,
            "branch_used": branch,
            "latency_s": round(time.time() - t0, 3),
            "refine_rounds": rounds,
        }

    @staticmethod
    def _clean_sql_block(text: str) -> str:
        """Extract clean SQL string from model completion."""
        import re
        if not text:
            return ""
        # Remove thinking/reasoning blocks
        text = re.sub(r"<(?:thought|think)>.*?</(?:thought|think)>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
        # Check for parameter tag
        m_param = re.search(r"<parameter=sql_query>(.*?)</parameter>", text, flags=re.DOTALL | re.IGNORECASE)
        if m_param:
            return m_param.group(1).strip()
        # Check for markdown code fence
        m = re.search(r"```(?:sql)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
        if m:
            return m.group(1).strip()
        # Check for SELECT statement directly
        m_select = re.search(r"\b(SELECT\b[\s\S]+)", text, flags=re.IGNORECASE)
        if m_select:
            cand = m_select.group(1).strip()
            # Strip trailing tags or SQL comment lines
            cand = re.split(r"</?(?:parameter|function)>", cand)[0].strip()
            cand_lines = [
                line for line in cand.splitlines()
                if line.strip() and not line.strip().startswith("--")
            ]
            return "\n".join(cand_lines).strip()
        lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("--")]
        return " ".join(lines).strip()

    @staticmethod
    def _clean_mql_pipeline(text: str) -> Optional[List[Dict[str, Any]]]:
        """Extract aggregation pipeline list from model completion."""
        import json
        import re
        if not text:
            return None
        # Strip markdown code fences if present
        fence = re.search(r"```(?:json|javascript|js|mql)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
        candidate = fence.group(1).strip() if fence else text.strip()
        m = re.search(r"\[\s*\{[\s\S]*\}\s*\]", candidate)
        if not m:
            m = re.search(r"\[\s*\{[\s\S]*\}\s*\]", text)
        if m:
            raw = m.group(0)
            try:
                data = json.loads(raw)
                if isinstance(data, list):
                    return data
            except Exception:
                # Normalize unquoted JS keys / single-quoted strings / trailing commas
                parts = re.split(r'("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')', raw)
                out = []
                for i, part in enumerate(parts):
                    if i % 2 == 1:
                        if part.startswith("'"):
                            part = '"' + part[1:-1].replace('"', '\\"') + '"'
                        out.append(part)
                    else:
                        part = re.sub(r'(?<!["\w])([\$a-zA-Z_][\$\w.]*)\s*:', r'"\1":', part)
                        out.append(part)
                normalized = re.sub(r",\s*([}\]])", r"\1", "".join(out))
                try:
                    data = json.loads(normalized)
                    if isinstance(data, list):
                        return data
                except Exception:
                    pass
        return None
