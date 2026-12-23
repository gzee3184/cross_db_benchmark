"""Preprocessing driver for CHESS — builds MinHashLSH + Chroma vector DB.

Runs CHESS's canonical preprocess step once per BIRD dev database. Uses the
same monkey-patches as run_chess.py to redirect OpenAIEmbeddings to the local
HuggingFace mpnet embedder (because our AWS account lacks bedrock:InvokeModel
permission for embedding models).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

WORKSPACE = Path(os.environ.get("SOTA_WORKSPACE", str(Path(__file__).resolve().parents[4] / "sota_comparison")))
CHESS_DIR = WORKSPACE / "chess/repo"
BIRD_DEV = WORKSPACE / "bird_dev_dl/dev_20240627"

os.environ.setdefault("DB_ROOT_DIRECTORY", str(BIRD_DEV / "dev_databases"))
os.environ.setdefault("DB_ROOT_PATH", str(BIRD_DEV))
os.environ.setdefault("OPENAI_API_KEY", "dummy")
for k in ("GCP_PROJECT", "GCP_REGION", "GCP_CREDENTIALS", "GOOGLE_CLOUD_PROJECT"):
    os.environ[k] = ""

sys.path.insert(0, str(CHESS_DIR / "src"))

# Compat shim: langchain 1.x moved schemas to langchain_core. CHESS imports
# `from langchain.schema.document import Document`. Re-export the new path
# under the old name so CHESS imports resolve without repo edits.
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

# Same patches as run_chess.py
import langchain_openai  # noqa: E402
from langchain_huggingface import HuggingFaceEmbeddings  # noqa: E402

_MPNET = None


def _get_mpnet():
    global _MPNET
    if _MPNET is None:
        _MPNET = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-mpnet-base-v2",
            model_kwargs={"device": "cpu"},
            encode_kwargs={"batch_size": 64},
        )
    return _MPNET


class _PatchedOpenAIEmbeddings:
    def __init__(self, *_, **__):
        self._hf = _get_mpnet()

    def embed_query(self, text):
        return self._hf.embed_query(text)

    def embed_documents(self, texts):
        return self._hf.embed_documents(list(texts))


langchain_openai.OpenAIEmbeddings = _PatchedOpenAIEmbeddings  # type: ignore

# Also patch the EMBEDDING_FUNCTION already-imported-at-module-top in
# database_utils.db_catalog.preprocess (this import triggers the OpenAI
# constructor the first time, which would fail without the patch). By
# forcing our patched class to shadow the base, the first construction
# inside that module now returns our HF wrapper.
import importlib  # noqa: E402

# Force re-import of the preprocess module so it picks up our patched
# OpenAIEmbeddings class.
if "database_utils.db_catalog.preprocess" in sys.modules:
    importlib.reload(sys.modules["database_utils.db_catalog.preprocess"])

from database_utils.db_values.preprocess import make_db_lsh  # noqa: E402
from database_utils.db_catalog.preprocess import make_db_context_vec_db  # noqa: E402
import logging  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

AVAILABLE_DBS = [
    "california_schools", "card_games", "debit_card_specializing",
    "european_football_2", "formula_1",
]

SIGNATURE_SIZE = 100  # upstream run_preprocess.sh uses 100
N_GRAM = 3
THRESHOLD = 0.01


def preprocess_db(db_id: str) -> None:
    db_dir = BIRD_DEV / "dev_databases" / db_id
    print(f"[preprocess] {db_id} ...")
    # 1) LSH over distinct text cell values
    try:
        make_db_lsh(
            str(db_dir),
            signature_size=SIGNATURE_SIZE,
            n_gram=N_GRAM,
            threshold=THRESHOLD,
            verbose=True,
        )
    except Exception as e:
        print(f"[preprocess] {db_id} LSH failed: {e}")
        raise
    # 2) Chroma vector DB over column descriptions
    try:
        make_db_context_vec_db(str(db_dir), use_value_description=True)
    except Exception as e:
        print(f"[preprocess] {db_id} context vec DB failed: {e}")
        raise
    print(f"[preprocess] {db_id} done.")


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbs", nargs="+", default=AVAILABLE_DBS)
    args = ap.parse_args()
    # warm up the HF model once
    _get_mpnet()
    for db in args.dbs:
        preprocess_db(db)
    print("All preprocessing complete.")


if __name__ == "__main__":
    main()
