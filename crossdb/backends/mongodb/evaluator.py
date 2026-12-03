"""Official TEND benchmark evaluator for MongoDB document results."""

import json
import re
from collections import Counter
from typing import Any, Dict, List, Optional


EXC_SURPLUS_BOUND = 1
SUBSET_MATCH_ROW_CAP = 500


def _canon(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _canon(v) for k, v in sorted(obj.items()) if k != "_id"}
    if isinstance(obj, list):
        return [_canon(x) for x in obj]
    if isinstance(obj, float):
        return round(obj, 4)
    return str(obj)


def document_to_key(doc: Dict[str, Any]) -> str:
    """Serialize a document into a deterministic canonical string for set comparison."""
    return json.dumps(_canon(doc), ensure_ascii=False, sort_keys=True, default=str)


def row_values_key(row: Any) -> str:
    """Canonical key of a row's VALUES, ignoring top-level field names."""
    if isinstance(row, dict):
        vals = [v for k, v in row.items() if k != "_id"]
        return json.dumps(sorted(document_to_key(v) for v in vals), ensure_ascii=False)
    return document_to_key(row)


def _row_values_counter(row: Any) -> Counter:
    if isinstance(row, dict):
        return Counter(document_to_key(v) for k, v in row.items() if k != "_id")
    return Counter([document_to_key(row)])


def _row_pair_matches(gold: Counter, pred: Counter, max_surplus: Optional[int]) -> bool:
    if max_surplus is not None and (sum(pred.values()) - sum(gold.values())) > max_surplus:
        return False
    return all(pred.get(value, 0) >= count for value, count in gold.items())


def _has_perfect_subset_matching(
    gold: List[Counter], pred: List[Counter], max_surplus: Optional[int]
) -> bool:
    """Each gold row matches a distinct predicted row whose values superset it."""
    if len(pred) > SUBSET_MATCH_ROW_CAP:
        gold_multiset = Counter(tuple(sorted(c.items())) for c in gold)
        pred_multiset = Counter(tuple(sorted(c.items())) for c in pred)
        return gold_multiset == pred_multiset

    adjacency = [
        [j for j, pred_row in enumerate(pred) if _row_pair_matches(gold_row, pred_row, max_surplus)]
        for gold_row in gold
    ]
    match_pred_to_gold = [-1] * len(pred)

    def _augment(gold_index: int, seen: List[bool]) -> bool:
        for pred_index in adjacency[gold_index]:
            if seen[pred_index]:
                continue
            seen[pred_index] = True
            owner = match_pred_to_gold[pred_index]
            if owner == -1 or _augment(owner, seen):
                match_pred_to_gold[pred_index] = gold_index
                return True
        return False

    for gold_index in range(len(gold)):
        if not _augment(gold_index, [False] * len(pred)):
            return False
    return True


def _is_order_sensitive(gold_mql: Optional[str]) -> bool:
    if not gold_mql:
        return False
    return bool(re.search(r'"?\$sort"?\s*:', gold_mql))


class TENDEvaluator:
    """Computes official Execution Accuracy (EXC) and Execution F1 (EXF1) for TEND."""

    @staticmethod
    def compare_documents(
        gold_docs: Optional[List[Dict[str, Any]]],
        pred_docs: Optional[List[Dict[str, Any]]],
        gold_mql: Optional[str] = None,
    ) -> Dict[str, float]:
        """Compute name-insensitive execution match and row-multiset F1."""
        if gold_docs is None or pred_docs is None:
            return {"exact_match": 0.0, "precision": 0.0, "recall": 0.0, "f1": 0.0}

        if not gold_docs and not pred_docs:
            return {"exact_match": 1.0, "precision": 1.0, "recall": 1.0, "f1": 1.0}

        # Execution Accuracy (EXC): value-superset matching with surplus bound
        exc_ok = False
        if len(gold_docs) == len(pred_docs):
            gold_counters = [_row_values_counter(r) for r in gold_docs]
            pred_counters = [_row_values_counter(r) for r in pred_docs]
            if _is_order_sensitive(gold_mql):
                exc_ok = all(
                    _row_pair_matches(g, p, EXC_SURPLUS_BOUND)
                    for g, p in zip(gold_counters, pred_counters)
                )
            else:
                exc_ok = _has_perfect_subset_matching(
                    gold_counters, pred_counters, EXC_SURPLUS_BOUND
                )

        # Row-multiset F1 (EXF1)
        if not pred_docs or not gold_docs:
            return {"exact_match": 1.0 if exc_ok else 0.0, "precision": 0.0, "recall": 0.0, "f1": 0.0}

        pred_counter = Counter(row_values_key(r) for r in pred_docs)
        gold_counter = Counter(row_values_key(r) for r in gold_docs)
        overlap = sum((pred_counter & gold_counter).values())
        if overlap == 0:
            return {"exact_match": 1.0 if exc_ok else 0.0, "precision": 0.0, "recall": 0.0, "f1": 0.0}

        precision = overlap / sum(pred_counter.values())
        recall = overlap / sum(gold_counter.values())
        f1 = (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0

        return {
            "exact_match": 1.0 if exc_ok else 0.0,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
