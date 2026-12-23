"""Thin Bedrock Runtime wrapper for Claude Sonnet 4.6 via the Converse API.

Shared by the DIN-SQL and DAIL-SQL drivers. Tracks token usage and wall time
so we can aggregate cost/latency metrics later.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.config import Config

MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-4-6")


@dataclass
class CallStats:
    input_tokens: int = 0
    output_tokens: int = 0
    wall_time_s: float = 0.0
    n_calls: int = 0
    errors: list[str] = field(default_factory=list)

    def record(self, usage: dict[str, Any] | None, elapsed: float, error: str | None = None) -> None:
        self.n_calls += 1
        self.wall_time_s += elapsed
        if usage:
            self.input_tokens += int(usage.get("inputTokens") or 0)
            self.output_tokens += int(usage.get("outputTokens") or 0)
        if error:
            self.errors.append(error)

    def to_dict(self) -> dict[str, Any]:
        return {
            "n_calls": self.n_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "wall_time_s": round(self.wall_time_s, 3),
            "errors": self.errors[-5:],  # last 5 for debugging
        }


_client = None


def _client_instance():
    global _client
    if _client is None:
        _client = boto3.client(
            "bedrock-runtime",
            region_name="us-east-1",
            config=Config(
                retries={"max_attempts": 6, "mode": "adaptive"},
                read_timeout=120,
                connect_timeout=10,
            ),
        )
    return _client


def converse(prompt: str, *, system: str | None = None,
             temperature: float = 0.0, max_tokens: int = 2048,
             stats: CallStats | None = None,
             retries: int = 3) -> str:
    """Run a single turn through Claude Sonnet 4.6. Returns the text output.

    Retries on throttling. Does NOT cache — we want clean numbers per run.
    """
    kwargs: dict[str, Any] = {
        "modelId": MODEL_ID,
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "inferenceConfig": {"temperature": temperature, "maxTokens": max_tokens},
    }
    if system:
        kwargs["system"] = [{"text": system}]

    last_err: Exception | None = None
    start_total = time.perf_counter()
    for attempt in range(retries + 1):
        start = time.perf_counter()
        try:
            resp = _client_instance().converse(**kwargs)
            elapsed = time.perf_counter() - start
            usage = resp.get("usage", {})
            if stats is not None:
                stats.record(usage, elapsed)
            content = resp["output"]["message"]["content"]
            for block in content:
                if "text" in block:
                    return block["text"]
            return ""
        except Exception as e:
            last_err = e
            msg = str(e).lower()
            if "throttl" in msg or "rate" in msg or "timeout" in msg:
                time.sleep(2 ** attempt)
                continue
            # Other errors: record and re-raise
            elapsed = time.perf_counter() - start
            if stats is not None:
                stats.record(None, elapsed, error=f"{type(e).__name__}:{e}")
            raise
    elapsed = time.perf_counter() - start_total
    if stats is not None:
        stats.record(None, elapsed, error=f"throttle_exhausted:{last_err}")
    raise RuntimeError(f"Bedrock failed after retries: {last_err}")
