#!/usr/bin/env python3
"""
Test the MCP pipeline on ALL available databases:
1. Weaviate Gorilla (Restaurants, E-commerce, etc.)
2. Original 5 BIRD databases
3. New 6 BIRD databases (Financial, Superhero, etc.)

Usage:
    python3 src/test_gorilla/test_full_benchmark.py [--n 50] [--all]
"""

import json
import sys
import re
import os
import random
import time
import argparse
from pathlib import Path
from collections import defaultdict

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent.parent / ".env")

from src.mcp.server import MCPServer
from src.utils.weaviate_fc_utils import build_weaviate_query_tool_for_openai
from src.lm.lm import LMService
from src.utils.schema_cache import SchemaCache
from src.utils.learning_cache import LearningCache
from src.utils.embeddings import get_embedding, cosine_similarity
from src.utils.field_kg import FieldLevelKnowledgeGraph

# The 5 ORIGINAL databases
OLD_DBS = [
    'california_schools', 'card_games', 'debit_card_specializing',
    'european_football_2', 'formula_1'
]

# The 6 NEW databases
NEW_DBS = [
    'codebase_community', 'financial', 'student_club',
    'superhero', 'thrombosis_prediction', 'toxicology'
]

ALL_DBS = OLD_DBS + NEW_DBS

def estimate_tokens(text: str) -> int:
    return len(text) // 4

def convert_name(db: str, table: str) -> str:
    """Convert db_id + table_name to PascalCase collection name."""
    def pascal(n): return ''.join(p.capitalize() for p in n.split('_'))
    return f"{pascal(db)}{pascal(table)}"

def load_new_bird_queries() -> list:
    """Load queries ONLY from the 6 new BIRD databases."""
    queries = []
    dev_file = Path("data/bird-benchmark/dev_20240627/dev.json")
    if not dev_file.exists():
        print(f"ERROR: {dev_file} not found!")
        return queries
    
    all_q = json.loads(dev_file.read_text())
    
    for q in all_q:
        if q['db_id'] not in ALL_DBS:
            continue
        # Only non-JOIN queries (can map to single collection)
        if 'JOIN' in q['SQL'].upper():
            continue
        match = re.search(r'FROM\s+(\w+)', q['SQL'], re.IGNORECASE)
        if match:
            table = match.group(1)
            coll = convert_name(q['db_id'], table)
            queries.append({
                "question": q['question'],
                "expected_collection": coll,
                "expected_ast": None,
                "source": f"bird_{q['db_id']}",
                "sql": q['SQL']
            })
    
    return [q for q in queries if q.get("expected_collection")]


def load_weaviate_queries() -> list:
    """Load queries from weaviate-gorilla.json (Retail, Movie, etc.)."""
    queries = []
    file_path = Path("data/weaviate-gorilla.json")
    if not file_path.exists():
        print(f"ERROR: {file_path} not found!")
        return queries
        
    data = json.loads(file_path.read_text())
    for item in data:
        # Weaviate Gorilla dataset has 'natural_language_command' and 'ground_truth_query'
        if 'ground_truth_query' in item and 'target_collection' in item['ground_truth_query']:
            queries.append({
                "question": item['natural_language_command'],
                "expected_collection": item['ground_truth_query']['target_collection'],
                "expected_ast": item['ground_truth_query'], # Keep full AST for future use
                "source": "weaviate_gorilla",
                "sql": None
            })
    return queries


class FinalPipeline:
    def __init__(self, server: MCPServer, learning: LearningCache, args):
        self.server = server
        self.learning = learning
        self.args = args
        self.cache = SchemaCache(cache_dir=".cache_final_best")
        
        print("Building Field-Level Knowledge Graph...")
        self.kg = FieldLevelKnowledgeGraph(server.schemas)
        total_edges = sum(len(v) for v in self.kg.relationships.values())
        print(f"  KG: {total_edges} edges across {len(self.kg.relationships)} tables")
        
        print(f"Computing embeddings for {len(server.schemas)} collections...")
        self.embeddings = {}
        for i, (name, schema) in enumerate(server.schemas.items()):
            desc = schema.get('envisioned_use_case_overview', '') or schema.get('description', name)
            text = f"{name}: {desc}"
            kg_ctx = ""
            if not args.no_kg:
                kg_ctx = self.kg.get_context(name)
            if kg_ctx: text += f" {kg_ctx}"
            self.embeddings[name] = get_embedding(text, model="local")
            if i % 10 == 0: print(".", end="", flush=True)
        print(" Done.")

    def discover(self, query: str, top_k: int = 5) -> list:
        query_emb = get_embedding(query, model="local")
        scores = []
        for name, emb in self.embeddings.items():
            sim = cosine_similarity(list(query_emb), list(emb))
            scores.append((name, sim))
        
        scores = sorted(scores, key=lambda x: x[1], reverse=True)
        
        # Override Stage 1 if no-embedding requested (Test KG Power)
        if self.args.no_embedding:
            scores = [(name, 0.0) for name, _ in scores]
        
        # Stage 2: Query-aware KG boost (only boosts relevant neighbors)
        if not self.args.no_kg:
            scores = self.kg.query_aware_boost(scores, query, top_n=3)
        
        # Stage 3: Property-match re-ranking (more keyword matches = higher rank)
        if not self.args.no_rerank:
            scores = self.kg.property_match_rerank(scores, query, weight=0.15)
        
        # Stage 4: Learning cache boost (in-session only by default)
        if self.learning:
            for i, (name, score) in enumerate(scores):
                boost = self.learning.get_boost(query, name) / 1000
                scores[i] = (name, score + boost)
            scores.sort(key=lambda x: x[1], reverse=True)
            
        return [name for name, _ in scores[:top_k]]
    
    def generate(self, lm, question: str, candidates: list) -> dict:
        prompt = f"Q: {question}\n\nCollections:\n\n"
        schema_dict = {}
        total_tokens = estimate_tokens(prompt)
        
        for coll in candidates:
            cached = self.cache.get(coll, compressed=True)
            if cached is None:
                schema = self.server.get_collection_schema(coll, compressed=False)
                if schema:
                    self.cache.set(coll, schema)
                    cached = self.cache.get(coll, compressed=True)
            
            if cached:
                schema_str = f"## {coll}\n"
                kg_ctx = ""
                if not self.args.no_kg:
                    kg_ctx = self.kg.get_context(coll)
                if kg_ctx: schema_str += f"  {kg_ctx}\n"
                if self.learning:
                    hint = self.learning.get_collection_hint(coll)
                    if hint: schema_str += f"  {hint}\n"
                
                props = cached.get("properties", {})
                if isinstance(props, dict):
                    for name, info in list(props.items())[:10]:
                        t = info.get('type', '?') if isinstance(info, dict) else info
                        schema_str += f"  - {name} ({t})\n"
                schema_str += "\n"
                
                tokens = estimate_tokens(schema_str)
                if total_tokens + tokens <= 2500:
                    prompt += schema_str
                    total_tokens += tokens
                    schema_dict[coll] = cached
        
        if not schema_dict:
            return {"error": "No schemas", "collection": None, "tokens": total_tokens}
        
        tool = build_weaviate_query_tool_for_openai(prompt, list(schema_dict.keys()))
        
        try:
            response = lm.one_step_function_selection_test(question, [tool], False)
            if response is None:
                return {"error": "No tool call", "collection": None, "tokens": total_tokens}
            
            args = json.loads(response[0].function.arguments)
            return {
                "collection": args.get("collection_name"),
                "query_args": args,
                "schema_used": list(schema_dict.keys()), # For debugging
                "tokens": total_tokens,
                "candidates": candidates
            }
        except Exception as e:
            return {"error": str(e), "collection": None, "tokens": total_tokens}


def main():
    parser = argparse.ArgumentParser(description="Ablation Test Runner")
    parser.add_argument("--n", type=int, default=20, help="Number of queries to test (default: 20)")
    parser.add_argument("--all", action="store_true", help="Test ALL available queries (overrides --n)")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    parser.add_argument("--persistent", action="store_true", help="Use persistent learning cache")
    parser.add_argument("--no-kg", action="store_true", help="ABLATION: Disable KG Boost")
    parser.add_argument("--no-embedding", action="store_true", help="ABLATION: Disable Semantic Embedding (Pure Keyword/Structural)")
    parser.add_argument("--no-rerank", action="store_true", help="ABLATION: Disable Property Matching")
    args = parser.parse_args()
    
    random.seed(args.seed)
    
    print("=" * 60)
    print(f"ABLATION TEST RUNNER")
    print(f"Flags: Embedding={'OFF' if args.no_embedding else 'ON'}, KG={'OFF' if args.no_kg else 'ON'}, Rerank={'OFF' if args.no_rerank else 'ON'}")
    print("=" * 60)
    
    # Load queries
    bird_queries = load_new_bird_queries() # Actually loads ALL if filter is removed or updated
    weaviate_queries = load_weaviate_queries()
    
    all_queries = bird_queries + weaviate_queries
    random.shuffle(all_queries)
    
    if args.all:
        test_queries = all_queries
        print(f"Testing ALL {len(test_queries)} available queries")
    else:
        test_queries = all_queries[:args.n]
    
    source_counts = defaultdict(int)
    for q in test_queries:
        source_counts[q['source']] += 1
    
    print(f"\nTotal available: {len(all_queries)} simple queries")
    print(f"Testing: {len(test_queries)}")
    for src, cnt in sorted(source_counts.items()):
        print(f"  {src}: {cnt}")
    
    # Load server with ALL data (existing + new)
    print("\nLoading MCPServer...")
    server = MCPServer.from_multiple_sources(
        "data/weaviate-gorilla.json",
        "data/bird-processor/bird-to-weaviate.json",
        "data/retail-world-weaviate.json",
        "data/movie-3-weaviate.json",
        "data/student-loan-weaviate.json",
        "data/chicago-crime-weaviate.json",
        "data/university-weaviate.json",
        "data/bird-benchmark/bird-collections.json"
    )
    print(f"  Collections loaded: {len(server.schemas)}")
    
    # Init pipeline
    learning = LearningCache(cache_dir=".learning_cache", persistent=args.persistent)
    print(f"  Learning cache: {'persistent (disk)' if args.persistent else 'fresh (in-memory only)'}")
    api_key = os.environ.get("NVIDIA_API_KEY")
    if not api_key:
        print("ERROR: NVIDIA_API_KEY not set!")
        return
    lm = LMService("openai", "openai/gpt-oss-120b", api_key=api_key)
    pipeline = FinalPipeline(server, learning, args)
    
    # Run test
    correct = 0
    in_topk = 0
    errors = 0
    per_db_correct = defaultdict(int)
    per_db_total = defaultdict(int)
    
    results = []
    start_time = time.time()
    
    for i, q in enumerate(test_queries):
        question = q["question"]
        expected = q["expected_collection"]
        source = q["source"]
        db_name = source.replace("bird_", "")
        per_db_total[db_name] += 1
        
        candidates = pipeline.discover(question, top_k=5)
        result = pipeline.generate(lm, question, candidates)
        
        got_coll = result.get("collection")
        match = got_coll == expected
        
        if match:
            correct += 1
            per_db_correct[db_name] += 1
        if expected in candidates:
            in_topk += 1
        if result.get("error"):
            errors += 1
        
        elapsed = time.time() - start_time
        sym = "✓" if match else "✗"
        print(f"  {sym} [{i+1}/{len(test_queries)}] {db_name} | Expected: {expected} | Got: {got_coll} | {elapsed/(i+1):.1f}s/q")
        
        results.append({
            "question": question,
            "expected": expected,
            "got": got_coll,
            "match": match,
            "source": source,
            "candidates": candidates,
            "error": result.get("error")
        })
    
    elapsed = time.time() - start_time
    
    # Results
    print(f"\n{'=' * 60}")
    print("NEW BIRD DATABASE RESULTS")
    print(f"{'=' * 60}")
    print(f"Overall Accuracy:    {correct}/{len(test_queries)} ({correct/len(test_queries)*100:.1f}%)")
    print(f"Discovery Rate:      {in_topk}/{len(test_queries)} ({in_topk/len(test_queries)*100:.1f}%)")
    print(f"Errors:              {errors}/{len(test_queries)}")
    print(f"Total Time:          {elapsed:.1f}s ({elapsed/len(test_queries):.1f}s/query)")
    
    print(f"\nPer-Database Accuracy:")
    for db in sorted(per_db_total.keys()):
        total = per_db_total[db]
        correct_db = per_db_correct[db]
        pct = correct_db / total * 100 if total > 0 else 0
        print(f"  {db:30s} {correct_db}/{total} ({pct:.1f}%)")
    
    print(f"{'=' * 60}")
    
    # Save results
    prefix = "results/phase1_final/ablation"
    configs = []
    if args.no_embedding: configs.append("no_embedding")
    if args.no_kg: configs.append("no_kg")
    if args.no_rerank: configs.append("no_rerank")
    config_str = "_".join(configs) if configs else "full"
    
    results_file = Path(f"{prefix}_{config_str}_n{args.n if not args.all else 'ALL'}.json")
    results_file.parent.mkdir(parents=True, exist_ok=True)
    
    results_file.write_text(json.dumps({
        "config": {"no_embedding": args.no_embedding, "no_kg": args.no_kg, "no_rerank": args.no_rerank},
        "overall_accuracy": correct / len(test_queries),
        "discovery_rate": in_topk / len(test_queries),
        "per_database": {db: {"correct": per_db_correct[db], "total": per_db_total[db]} 
                        for db in per_db_total},
        "n": len(test_queries),
        "elapsed_seconds": elapsed,
        "results": results
    }, indent=2))
    print(f"\nResults saved to {results_file}")


if __name__ == "__main__":
    main()
