"""Load DIN-SQL's original prompt strings verbatim from DIN-SQL_BIRD.py.

The upstream file imports langchain and instantiates ChatOpenAI at module
scope, so we can't import it directly. Instead, we AST-parse the file and
exec only the top-level string constant assignments (TEMPLATE / PROMPT
suffixes). This keeps DIN-SQL's actual prompts — few-shot examples, system
messages, formatting — identical to the original while letting us call
Bedrock for inference.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

_DEFAULT_WORKSPACE = Path(__file__).resolve().parents[4] / "sota_comparison"
DIN_SQL_FILE = Path(
    os.environ.get(
        "DIN_SQL_FILE",
        str(Path(os.environ.get("SOTA_WORKSPACE", str(_DEFAULT_WORKSPACE))) / "din_sql" / "DIN-SQL_BIRD.py"),
    )
)


def load_prompts() -> dict[str, str]:
    src = DIN_SQL_FILE.read_text()
    tree = ast.parse(src)
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                continue
            name = target.id
            if not (name.endswith("_TEMPLATE") or name.endswith("_PROMPT")):
                continue
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                out[name] = node.value.value
    return out


PROMPTS = load_prompts()

# Required templates — fail loudly if upstream renamed any.
REQUIRED = [
    "SYSTEM_SCHEMA_LINKING_TEMPLATE", "HUMAN_SCHEMA_LINKING_TEMPLATE",
    "SYSTEM_CLASSIFICATION_TEMPLATE", "HUMAN_CLASSIFICATION_TEMPLATE",
    "SYSTEM_EASY_CLASS_TEMPLATE", "HUMAN_EASY_CLASS_TEMPLATE",
    "SYSTEM_NON_NESTED_CLASS_TEMPLATE", "HUMAN_NON_NESTED_CLASS_TEMPLATE",
    "SYSTEM_NESTED_CLASS_TEMPLATE", "HUMAN_NESTED_CLASS_TEMPLATE",
    "SYSTEM_SELF_CORRECTION_PROMPT", "HUMAN_SELF_CORRECTION_PROMPT",
]
for k in REQUIRED:
    if k not in PROMPTS:
        raise RuntimeError(f"Missing prompt template in upstream DIN-SQL: {k}")

if __name__ == "__main__":
    for k, v in PROMPTS.items():
        print(f"{k}: {len(v)} chars")
