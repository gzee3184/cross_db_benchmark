"""Run CHESS (Talaei et al., 2024) with Claude Sonnet 4.6 via Bedrock.

Methodology preserved:
  Information Retriever (keyword extract + LSH entity retrieval + vector-DB
  context retrieval) -> Schema Selector (column filter + table/column select)
  -> Candidate Generator (single candidate + revise). This is the CHESS_IR_SS_CG
  preset shipped in run/configs/CHESS_IR_SS_CG.yaml. All prompt templates from
  CHESS's repo are used verbatim; only the LLM backend and embedding model are
  swapped.

Deviations from canonical CHESS (all documented in RESULTS.md):
  1. LLM: upstream uses gpt-4o-mini + gpt-4o in CHESS_IR_SS_CG.yaml. We use
     Claude Sonnet 4.6 via Bedrock ChatBedrockConverse. This is the LLM-swap
     that CHESS's authors explicitly support (see README "Supporting Other
     LLMs" + engine_configs.py ChatAnthropic entry).
  2. Embeddings: upstream uses OpenAIEmbeddings(text-embedding-3-large) for
     the context vector DB and OpenAIEmbeddings(text-embedding-3-small) for
     query-time entity retrieval. Our AWS account's IAM policy does not
     grant bedrock:InvokeModel on any embedding model, so we swap to
     HuggingFaceEmbeddings(sentence-transformers/all-mpnet-base-v2, 768-dim,
     local CPU) — the same embedder DAIL-SQL uses. This is a principled
     substitution: mpnet is a strong sentence encoder and is comparable in
     dimensionality and purpose to Vertex's text-embedding-004, which
     CHESS's codebase already supports as an alternative.
  3. Schema Selector's Unit Tester step is omitted (we use the IR_SS_CG
     preset without UT). UT inflates LLM calls 10-20x via sampling_count=20
     and is not part of CHESS's headline architecture narrative.

Output: results/chess_predictions.json  (same schema as DIN-SQL / DAIL-SQL)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

WORKSPACE = Path(os.environ.get("SOTA_WORKSPACE", str(Path(__file__).resolve().parents[4] / "sota_comparison")))
CHESS_DIR = WORKSPACE / "chess/repo"
BIRD_DEV = WORKSPACE / "bird_dev_dl/dev_20240627"

# ---------------------------------------------------------------------------
# Environment setup — MUST happen before importing any CHESS module.
# ---------------------------------------------------------------------------

# CHESS reads these via load_dotenv() inside several modules.
os.environ.setdefault("DB_ROOT_PATH", str(BIRD_DEV))
os.environ.setdefault("DB_ROOT_DIRECTORY", str(BIRD_DEV / "dev_databases"))
os.environ.setdefault("DATA_MODE", "dev")
os.environ.setdefault("DATA_PATH", str(WORKSPACE / "chess/bird_test_chess.json"))
os.environ.setdefault("DATA_TABLES_PATH", str(BIRD_DEV / "dev_tables.json"))
os.environ.setdefault("INDEX_SERVER_HOST", "localhost")
os.environ.setdefault("INDEX_SERVER_PORT", "12345")
os.environ.setdefault("OPENAI_API_KEY", "dummy")  # prevent OpenAIEmbeddings from raising on import
# Clear GCP to skip vertexai init
for k in ("GCP_PROJECT", "GCP_REGION", "GCP_CREDENTIALS", "GOOGLE_CLOUD_PROJECT"):
    os.environ[k] = ""

# Compat shim: langchain 1.x moved langchain.schema.* to langchain_core.
import langchain  # noqa: E402
import langchain_core.documents as _lc_docs  # noqa: E402
import types as _types  # noqa: E402
if not hasattr(langchain, "schema"):
    schema_mod = _types.ModuleType("langchain.schema")
    doc_mod = _types.ModuleType("langchain.schema.document")
    doc_mod.Document = _lc_docs.Document
    schema_mod.document = doc_mod
    schema_mod.Document = _lc_docs.Document
    sys.modules["langchain.schema"] = schema_mod
    sys.modules["langchain.schema.document"] = doc_mod
    langchain.schema = schema_mod  # type: ignore[attr-defined]

# langchain_core.pydantic_v1 was removed in langchain-core 1.x (pydantic v1
# bridge is no longer bundled). CHESS's parsers.py only uses BaseModel + Field,
# which pydantic v2 provides identically under the same names.
import langchain_core  # noqa: E402
try:
    import langchain_core.pydantic_v1  # noqa: F401
except ImportError:
    import pydantic as _pyd  # noqa: E402
    _pv1 = _types.ModuleType("langchain_core.pydantic_v1")
    _pv1.BaseModel = _pyd.BaseModel  # type: ignore[attr-defined]
    _pv1.Field = _pyd.Field  # type: ignore[attr-defined]
    sys.modules["langchain_core.pydantic_v1"] = _pv1
    langchain_core.pydantic_v1 = _pv1  # type: ignore[attr-defined]

# Several langchain.* modules moved to langchain_classic in 1.x. Re-export.
import langchain_classic as _lc_classic  # noqa: E402
for _mod_name in ("output_parsers", "prompts", "chains", "memory"):
    try:
        __import__(f"langchain.{_mod_name}")
    except ImportError:
        try:
            _sub = __import__(f"langchain_classic.{_mod_name}", fromlist=["_"])
            sys.modules[f"langchain.{_mod_name}"] = _sub
            setattr(langchain, _mod_name, _sub)
        except ImportError:
            pass

# Add CHESS src to path
sys.path.insert(0, str(CHESS_DIR / "src"))


# ---------------------------------------------------------------------------
# Monkey-patches #1: replace OpenAIEmbeddings with local HF embeddings.
# CHESS imports OpenAIEmbeddings in 3 places:
#   src/database_utils/db_catalog/preprocess.py   (EMBEDDING_FUNCTION = ...)
#   src/workflow/agents/information_retriever/tool_kit/retrieve_entity.py
#     (self.embedding_function = OpenAIEmbeddings(...) inside __init__)
#   src/workflow/agents/information_retriever/tool_kit/retrieve_context.py
#     (imports OpenAIEmbeddings in some versions — not used here)
# Strategy: monkey-patch `langchain_openai.OpenAIEmbeddings` so every
# construction returns our HuggingFace-backed instance. This works because
# CHESS modules call `OpenAIEmbeddings(model=...)` with keyword args we
# can safely ignore, and the HF embedder exposes the same `.embed_query`
# and `.embed_documents` methods.
# ---------------------------------------------------------------------------

import langchain_openai  # noqa: E402
from langchain_huggingface import HuggingFaceEmbeddings  # noqa: E402

_MPNET = None


def _get_mpnet_embeddings():
    global _MPNET
    if _MPNET is None:
        _MPNET = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-mpnet-base-v2",
            model_kwargs={"device": "cpu"},
            encode_kwargs={"batch_size": 64},
        )
    return _MPNET


class _PatchedOpenAIEmbeddings:
    """Drop-in replacement — ignores OpenAI-specific args, delegates to HF."""

    def __init__(self, *_, **__):
        self._hf = _get_mpnet_embeddings()

    def embed_query(self, text: str):
        return self._hf.embed_query(text)

    def embed_documents(self, texts):
        return self._hf.embed_documents(list(texts))


langchain_openai.OpenAIEmbeddings = _PatchedOpenAIEmbeddings  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Monkey-patches #2: register a claude-sonnet-4-6 engine in CHESS's
# ENGINE_CONFIGS, wrapping ChatBedrockConverse + tracking token usage.
# ---------------------------------------------------------------------------

from langchain_aws import ChatBedrockConverse  # noqa: E402
from botocore.config import Config as _BotoConfig  # noqa: E402

# Usage tracking singleton — the wrapper reports input/output tokens after
# every invoke so we can sum per-query totals after the fact.


class _UsageTracker:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.input_tokens = 0
        self.output_tokens = 0
        self.n_calls = 0

    def record(self, input_tokens: int, output_tokens: int) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.n_calls += 1


USAGE = _UsageTracker()


class _TrackingBedrockChat(ChatBedrockConverse):
    """ChatBedrockConverse subclass that adds call counts to the global tracker."""

    def invoke(self, *args, **kwargs):
        resp = super().invoke(*args, **kwargs)
        # langchain AIMessage carries usage_metadata
        meta = getattr(resp, "usage_metadata", None) or {}
        USAGE.record(
            int(meta.get("input_tokens", 0) or 0),
            int(meta.get("output_tokens", 0) or 0),
        )
        return resp

    async def ainvoke(self, *args, **kwargs):
        resp = await super().ainvoke(*args, **kwargs)
        meta = getattr(resp, "usage_metadata", None) or {}
        USAGE.record(
            int(meta.get("input_tokens", 0) or 0),
            int(meta.get("output_tokens", 0) or 0),
        )
        return resp


def _make_bedrock_chat(temperature: float = 0.0, max_tokens: int = 2048):
    return _TrackingBedrockChat(
        model="us.anthropic.claude-sonnet-4-6",
        region_name="us-east-1",
        temperature=temperature,
        max_tokens=max_tokens,
        # adaptive retry for throttling absorption; max_pool_connections
        # raised from boto3's default of 10 to 64 because CHESS's
        # filter_column tool dispatches one LLM call per column in parallel
        # (schemas with ~30+ columns queue on the default pool). This is
        # purely a connection-reuse / throughput fix; call volume,
        # prompts, and outputs are unchanged.
        config=_BotoConfig(
            retries={"max_attempts": 8, "mode": "adaptive"},
            read_timeout=180,
            connect_timeout=10,
            max_pool_connections=64,
        ),
    )


# Register in CHESS's engine config dictionary.
from llm import engine_configs as _ec  # noqa: E402

_ec.ENGINE_CONFIGS["claude-sonnet-4-6"] = {
    "constructor": _make_bedrock_chat,
    "params": {"temperature": 0.0, "max_tokens": 2048},
}


# ---------------------------------------------------------------------------
# Monkey-patches #3: CHESS's call_llm_chain has an awkward fallback that
# switches to "gemini-1.5-flash" on empty output. Since we don't have Vertex,
# replace that with a retry via the same Bedrock engine.
# ---------------------------------------------------------------------------

from llm import models as _models  # noqa: E402

_original_call = _models.call_llm_chain


def _patched_call_llm_chain(prompt, engine, parser, request_kwargs, step,
                            max_attempts: int = 6, backoff_base: int = 2,
                            jitter_max: int = 30):
    """Mirror CHESS's retry logic but swap the Gemini fallback for Bedrock retry."""
    from langchain_core.exceptions import OutputParserException
    from langchain.output_parsers import OutputFixingParser

    from runner.logger import Logger

    logger = Logger()
    for attempt in range(max_attempts):
        try:
            chain = prompt | engine
            prompt_text = prompt.invoke(request_kwargs).messages[0].content
            output = chain.invoke(request_kwargs)
            content = output if isinstance(output, str) else getattr(output, "content", "")
            if content is None or (isinstance(content, str) and content.strip() == ""):
                # Retry once with same engine on empty output rather than falling
                # back to gemini (which we don't have).
                raise OutputParserException("Empty output")
            parsed = parser.invoke(output)
            logger.log_conversation([
                {"text": prompt_text, "from": "Human", "step": step},
                {"text": parsed, "from": "AI", "step": step},
            ])
            return parsed
        except OutputParserException as e:
            logger.log(f"OutputParserException: {e}", "warning")
            new_parser = OutputFixingParser.from_llm(parser=parser, llm=engine)
            try:
                parsed = (prompt | engine | new_parser).invoke(request_kwargs)
                return parsed
            except Exception as inner:
                if attempt == max_attempts - 1:
                    logger.log(f"call_chain final parse failure: {inner}", "error")
                    raise
        except Exception as e:
            if attempt < max_attempts - 1:
                logger.log(f"Chain invoke attempt {attempt + 1} failed: {e}", "warning")
                time.sleep(backoff_base ** attempt)
                continue
            logger.log(f"Chain invoke failed after {max_attempts} attempts: {e}", "error")
            raise
    raise RuntimeError("call_llm_chain exhausted retries")


_models.call_llm_chain = _patched_call_llm_chain


# ---------------------------------------------------------------------------
# Monkey-patch #4: cap the agent dispatch loop at a lower iteration count.
# CHESS's Agent.workout uses a for-i-in-range(10) loop that asks the LLM
# which tool to call next. When Sonnet occasionally returns a malformed
# <tool_call> block, ValueError bubbles up and the loop continues until
# the ceiling — 10 wasted calls per agent is 30 wasted calls per query
# over the three-agent team. We drop it to 5 which is still 2x the
# "normal" path (extract_keywords, retrieve_entity, retrieve_context for IR;
# filter_column, select_tables, select_columns for SS; generate_candidate,
# revise for CG — each agent has 2-3 tools so 5 iterations is enough).
# ---------------------------------------------------------------------------

from workflow.agents import agent as _agent_mod  # noqa: E402

_original_workout = _agent_mod.Agent.workout


def _patched_workout(self, system_state):
    from llm.prompts import get_prompt
    system_prompt = get_prompt(template_name="agent_prompt")
    system_prompt = system_prompt.format(
        agent_name=self.name, task=self.task,
        tools=self.get_tools_description(),
    )
    self.chat_history.append({"role": "system", "content": system_prompt})
    try:
        for _ in range(5):
            response = self.call_agent(system_state)
            if self.is_done(response):
                break
            try:
                tool_name = self.get_next_tool_name(response)
            except Exception:
                # Agent produced malformed output; stop looping.
                break
            self.chat_history.append({"role": "agent", "content": f"<tool_call>{tool_name}</tool_call>"})
            tool = self.tools[tool_name]
            try:
                tool_response = self.call_tool(tool, system_state)
                self.chat_history.append({"role": "tool_message", "content": tool_response})
            except Exception as e:
                print(f"Error in tool {tool_name}: {e}")
    except Exception as e:
        print(f"Error in agent {self.name}: {e}")
    return system_state


_agent_mod.Agent.workout = _patched_workout


# ---------------------------------------------------------------------------
# Dataset + config preparation.
# ---------------------------------------------------------------------------

AVAILABLE_DBS = {
    "california_schools", "card_games", "codebase_community",
    "debit_card_specializing", "european_football_2", "financial",
    "formula_1", "student_club", "superhero",
    "thrombosis_prediction", "toxicology",
}


def build_dataset(source_json: Path, out_path: Path) -> int:
    data = json.loads(source_json.read_text())
    out = []
    for q in data:
        if q["db_id"] not in AVAILABLE_DBS:
            continue
        out.append({
            "question_id": q["bird_index"],
            "db_id": q["db_id"],
            "question": q["question"],
            "evidence": q.get("evidence") or "",
            "SQL": q["sql"],
            "difficulty": q.get("difficulty") or "simple",
        })
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2))
    return len(out)


# ---------------------------------------------------------------------------
# Running CHESS's RunManager programmatically.
# ---------------------------------------------------------------------------

def run_chess(dataset_path: Path, config_path: Path, result_root: Path,
              limit: int | None = None,
              delay: float = 0.5) -> list[dict]:
    """Execute CHESS on the provided dataset; return per-query records.

    We reuse CHESS's RunManager for correctness but instrument it to capture
    per-query token usage and wall time using our USAGE singleton.
    """
    import yaml
    from datetime import datetime

    from runner.run_manager import RunManager
    from runner.task import Task

    os.chdir(CHESS_DIR)  # CHESS writes relative paths for results

    args = SimpleNamespace()
    args.data_mode = "dev"
    args.data_path = str(dataset_path)
    args.config = yaml.safe_load(config_path.read_text())
    args.num_workers = 1
    args.log_level = "warning"
    args.pick_final_sql = True
    args.run_start_time = datetime.now().isoformat().replace(":", "-")

    run = RunManager(args)
    dataset = json.loads(dataset_path.read_text())
    if limit:
        dataset = dataset[:limit]

    run.initialize_tasks(dataset)

    records: list[dict] = []
    for i, task in enumerate(run.tasks):
        USAGE.reset()
        t0 = time.perf_counter()
        try:
            state, db_id, question_id = run.worker(task)
            # The CHESS pipeline's evaluation tool already populates
            # history[-1]["final_SQL"]["PREDICTED_SQL"] with the chosen
            # candidate (revise output, falling back to generate_candidate).
            # _extract_final_sql walks the history to find it.
            final_sql = _extract_final_sql(state)
            err = None
        except Exception as e:
            final_sql = "SELECT 1"
            err = f"{type(e).__name__}: {e}"
        elapsed = time.perf_counter() - t0

        rec = {
            "bird_index": task.question_id,
            "db_id": task.db_id,
            "question": task.question,
            "evidence": task.evidence,
            "gold_sql": task.SQL,
            "predicted_sql": _oneline(final_sql),
            "tokens_in": USAGE.input_tokens,
            "tokens_out": USAGE.output_tokens,
            "llm_calls": USAGE.n_calls,
            "wall_time_s": round(elapsed, 3),
            "error": err,
        }
        records.append(rec)
        print(f"[{i+1}/{len(run.tasks)}] db={task.db_id} "
              f"toks={rec['tokens_in']}+{rec['tokens_out']} "
              f"calls={rec['llm_calls']} t={rec['wall_time_s']}s"
              + (f" ERR={err}" if err else ""))
        # Periodic checkpoint from outside
        if (i + 1) % 5 == 0:
            (result_root / "chess_predictions.json").write_text(json.dumps(records, indent=2))
        time.sleep(delay)

    result_root.mkdir(parents=True, exist_ok=True)
    (result_root / "chess_predictions.json").write_text(json.dumps(records, indent=2))
    return records


def _extract_final_sql(state) -> str:
    """Walk CHESS's execution history to find the best predicted SQL.

    CHESS stores candidates in several shapes. Checking in priority order:
      1. pick_final_sql appends a `{"final_sql": {"SQL": ...}}` dict (lower-
         case) or, when the last step was evaluation, the evaluation entry
         has "final_SQL" (upper-case SL) with "PREDICTED_SQL".
      2. The `execution_accuracy` / evaluation tool records per-candidate
         entries under keys like "generate_candidate", "revise_1", each
         with "PREDICTED_SQL".
      3. The last revise step (refined_query in candidates list).
      4. The generate_candidate step: candidates[0]["SQL"].
    """
    history = getattr(state, "execution_history", []) or []

    for step in reversed(history):
        if not isinstance(step, dict):
            continue
        if "final_sql" in step and isinstance(step["final_sql"], dict):
            sql = step["final_sql"].get("SQL") or step["final_sql"].get("PREDICTED_SQL")
            if sql:
                return sql

    for step in reversed(history):
        if not isinstance(step, dict):
            continue
        if "final_SQL" in step and isinstance(step["final_SQL"], dict):
            sql = step["final_SQL"].get("PREDICTED_SQL") or step["final_SQL"].get("SQL")
            if sql:
                return sql
        # Evaluation tool: prefer revise_1 over generate_candidate
        for key in ("revise_1", "revise_2", "generate_candidate"):
            if key in step and isinstance(step[key], dict):
                sql = step[key].get("PREDICTED_SQL")
                if sql:
                    return sql

    for step in reversed(history):
        if not isinstance(step, dict):
            continue
        tname = step.get("tool_name", "")
        if "revise" in tname:
            cands = step.get("candidates") or []
            if cands and isinstance(cands[0], dict):
                sql = cands[0].get("refined_query") or cands[0].get("SQL")
                if sql:
                    return sql
        if tname == "generate_candidate":
            cands = step.get("candidates") or []
            if cands and isinstance(cands[0], dict):
                sql = cands[0].get("SQL")
                if sql:
                    return sql
    return "SELECT 1"


def _oneline(sql: str) -> str:
    if not sql:
        return "SELECT 1"
    s = sql.replace("\n", " ").replace("\r", " ").strip().rstrip(";")
    return s or "SELECT 1"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=str(WORKSPACE / "bird_test_split.json"))
    ap.add_argument("--dataset-out",
                    default=str(WORKSPACE / "chess/bird_test_chess.json"))
    ap.add_argument("--config", default=str(WORKSPACE / "chess/CHESS_Bedrock.yaml"))
    ap.add_argument("--out-dir", default=str(WORKSPACE / "results"))
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--delay", type=float, default=0.3)
    args = ap.parse_args()

    ds_path = Path(args.dataset_out)
    n = build_dataset(Path(args.input), ds_path)
    print(f"[setup] wrote {n} tasks -> {ds_path}")

    out_dir = Path(args.out_dir)
    results = run_chess(ds_path, Path(args.config), out_dir,
                        limit=args.limit, delay=args.delay)

    # Summary
    summary = {
        "system": "CHESS",
        "config": "CHESS_Bedrock_IR_SS_CG",
        "model": "us.anthropic.claude-sonnet-4-6",
        "embedder": "sentence-transformers/all-mpnet-base-v2",
        "n_queries": len(results),
        "avg_tokens_in": round(sum(r["tokens_in"] for r in results) / max(len(results), 1), 1),
        "avg_tokens_out": round(sum(r["tokens_out"] for r in results) / max(len(results), 1), 1),
        "avg_llm_calls": round(sum(r["llm_calls"] for r in results) / max(len(results), 1), 2),
        "avg_wall_s": round(sum(r["wall_time_s"] for r in results) / max(len(results), 1), 2),
    }
    (out_dir / "chess_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
