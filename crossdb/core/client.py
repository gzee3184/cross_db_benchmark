"""Machine-agnostic unified Large Language Model client.

Supports both OpenAI-compatible endpoints (vLLM, SGLang, NIM, OpenAI)
and Anthropic-compatible endpoints (native Claude, Anthropic proxies).
"""

import os
from typing import Any, Dict, List, Optional


def load_env_file(filepath: Optional[str] = None) -> bool:
    """Load key-value pairs from file into os.environ without printing secrets."""
    if not filepath:
        candidates = [
            "anthropic.env",
            os.path.join(os.path.dirname(__file__), "..", "..", "anthropic.env"),
        ]
        for c in candidates:
            if os.path.exists(c):
                filepath = c
                break
    if not filepath or not os.path.exists(filepath):
        return False
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip("'\"")
                if val:
                    os.environ[key] = val
    return True


class LLMClient:
    """Unified client for inference across open-weight and proprietary models."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        timeout: float = 180.0,
    ):
        """Initialize the client.

        Args:
            base_url: Server URL.
            api_key: Authorization key or token.
            model: Model identifier.
            provider: 'anthropic' or 'openai'. Auto-detected if None.
            timeout: Network request timeout in seconds.
        """
        # Load local env file if available
        load_env_file()

        # Determine provider
        if provider:
            self.provider = provider.lower()
        elif os.environ.get("LLM_PROVIDER"):
            self.provider = os.environ["LLM_PROVIDER"].lower()
        elif os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            self.provider = "anthropic"
        else:
            self.provider = "openai"

        self.timeout = float(os.environ.get("LLM_TIMEOUT", str(timeout)))
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cache_read_tokens = 0
        self.total_cache_creation_tokens = 0
        self.call_count = 0

        if self.provider == "anthropic":
            self.base_url = (
                base_url
                or os.environ.get("ANTHROPIC_BASE_URL")
                or None
            )
            self.api_key = (
                api_key
                or os.environ.get("ANTHROPIC_API_KEY")
                or os.environ.get("ANTHROPIC_AUTH_TOKEN")
            )
            self.auth_token = os.environ.get("ANTHROPIC_AUTH_TOKEN")
            self.model = (
                model
                or os.environ.get("ANTHROPIC_MODEL")
                or "claude-haiku-5-5"
            )

            import anthropic
            headers = {}
            if self.auth_token:
                headers["Authorization"] = f"Bearer {self.auth_token}"
            if self.api_key:
                headers["x-api-key"] = self.api_key

            kwargs: Dict[str, Any] = {
                "timeout": self.timeout,
                "default_headers": headers,
            }
            if self.base_url:
                kwargs["base_url"] = self.base_url
            if self.api_key:
                kwargs["api_key"] = self.api_key

            self._client = anthropic.Anthropic(**kwargs)
        else:
            self.base_url = base_url or os.environ.get(
                "LM_BASE_URL", "http://localhost:30000/v1"
            )
            self.api_key = api_key or os.environ.get("LM_API_KEY", "EMPTY")
            self.model = model or os.environ.get("LM_MODEL", "default")

            try:
                from openai import OpenAI
                self._client = OpenAI(
                    base_url=self.base_url,
                    api_key=self.api_key,
                    timeout=self.timeout,
                )
            except ImportError:
                self._client = None

    def reset_metrics(self):
        """Reset token and call counters."""
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cache_read_tokens = 0
        self.total_cache_creation_tokens = 0
        self.call_count = 0

    def get_cost_summary(self, model: Optional[str] = None) -> Dict[str, Any]:
        """Calculate estimated cost based on tracked tokens.

        Pricing defaults for Haiku 3.5:
          $0.80 / 1M input tokens
          $4.00 / 1M output tokens
          $1.00 / 1M cache write tokens
          $0.08 / 1M cache read tokens
        """
        target_model = (model or self.model).lower()
        if "sonnet" in target_model:
            in_rate = 3.00
            out_rate = 15.00
            cw_rate = 3.75
            cr_rate = 0.30
        elif "opus" in target_model:
            in_rate = 15.00
            out_rate = 75.00
            cw_rate = 18.75
            cr_rate = 1.50
        else:
            # Default to Haiku rates
            in_rate = 0.80
            out_rate = 4.00
            cw_rate = 1.00
            cr_rate = 0.08

        input_cost = (self.total_input_tokens / 1_000_000) * in_rate
        output_cost = (self.total_output_tokens / 1_000_000) * out_rate
        cache_write_cost = (self.total_cache_creation_tokens / 1_000_000) * cw_rate
        cache_read_cost = (self.total_cache_read_tokens / 1_000_000) * cr_rate
        total_cost = input_cost + output_cost + cache_write_cost + cache_read_cost

        return {
            "calls": self.call_count,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cache_creation_tokens": self.total_cache_creation_tokens,
            "total_cache_read_tokens": self.total_cache_read_tokens,
            "total_tokens": self.total_input_tokens + self.total_output_tokens,
            "input_cost_usd": input_cost,
            "output_cost_usd": output_cost,
            "cache_cost_usd": cache_write_cost + cache_read_cost,
            "total_cost_usd": total_cost,
        }

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
    ) -> str:
        """Generate text from a prompt."""
        self.call_count += 1
        if self.provider == "anthropic":
            kwargs: Dict[str, Any] = {
                "model": self.model,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            }
            if system_prompt:
                kwargs["system"] = system_prompt

            response = self._client.messages.create(**kwargs)
            self.total_input_tokens += response.usage.input_tokens
            self.total_output_tokens += response.usage.output_tokens
            self.total_cache_creation_tokens += getattr(
                response.usage, "cache_creation_input_tokens", 0
            ) or 0
            self.total_cache_read_tokens += getattr(
                response.usage, "cache_read_input_tokens", 0
            ) or 0

            return "".join(
                b.text for b in response.content if getattr(b, "type", "") == "text"
            ).strip()

        # OpenAI fallback
        if self._client is None:
            raise ImportError("openai package required for OpenAI provider.")
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        extra_body = {}
        if os.environ.get("ENABLE_THINKING", "false").lower() not in ("true", "1", "yes"):
            extra_body["enable_thinking"] = False

        create_kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if extra_body:
            create_kwargs["extra_body"] = extra_body

        response = self._client.chat.completions.create(**create_kwargs)
        if getattr(response, "usage", None):
            self.total_input_tokens += getattr(response.usage, "prompt_tokens", 0)
            self.total_output_tokens += getattr(response.usage, "completion_tokens", 0)

        content = response.choices[0].message.content or ""
        return content.strip()

    def generate_tool_call(
        self,
        prompt: str,
        tools: List[Dict[str, Any]],
        system_prompt: Optional[str] = None,
        temperature: float = 0.0,
    ) -> Optional[Dict[str, Any]]:
        """Request structured tool calls from the model."""
        self.call_count += 1
        if self.provider == "anthropic":
            # Convert OpenAI tool definitions to Anthropic tool definitions
            anthropic_tools = []
            for t in tools:
                if t.get("type") == "function" and "function" in t:
                    fn = t["function"]
                    anthropic_tools.append({
                        "name": fn["name"],
                        "description": fn.get("description", ""),
                        "input_schema": fn.get("parameters", {"type": "object"}),
                    })
                elif "name" in t and "input_schema" in t:
                    anthropic_tools.append(t)

            kwargs: Dict[str, Any] = {
                "model": self.model,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": prompt}],
                "tools": anthropic_tools,
            }
            if system_prompt:
                kwargs["system"] = system_prompt
            if anthropic_tools:
                kwargs["tool_choice"] = {"type": "auto"}

            response = self._client.messages.create(**kwargs)
            self.total_input_tokens += response.usage.input_tokens
            self.total_output_tokens += response.usage.output_tokens
            self.total_cache_creation_tokens += getattr(
                response.usage, "cache_creation_input_tokens", 0
            ) or 0
            self.total_cache_read_tokens += getattr(
                response.usage, "cache_read_input_tokens", 0
            ) or 0

            for block in response.content:
                if getattr(block, "type", "") == "tool_use":
                    if isinstance(block.input, dict):
                        return block.input
                    elif isinstance(block.input, str):
                        import json
                        try:
                            return json.loads(block.input)
                        except Exception:
                            pass
            return None

        # OpenAI fallback
        if self._client is None:
            raise ImportError("openai package required for OpenAI provider.")
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        extra_body = {}
        if os.environ.get("ENABLE_THINKING", "false").lower() not in ("true", "1", "yes"):
            extra_body["enable_thinking"] = False

        create_kwargs = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": temperature,
        }
        if extra_body:
            create_kwargs["extra_body"] = extra_body

        response = self._client.chat.completions.create(**create_kwargs)
        if getattr(response, "usage", None):
            self.total_input_tokens += getattr(response.usage, "prompt_tokens", 0)
            self.total_output_tokens += getattr(response.usage, "completion_tokens", 0)

        def _parse_params(text: Optional[str]) -> Optional[Dict[str, Any]]:
            if not text:
                return None
            import json, re
            try:
                val = json.loads(text)
                if isinstance(val, dict):
                    return val
            except Exception:
                pass
            if "<parameter=" in text or "<function=" in text:
                params = {}
                for m in re.finditer(r"<parameter=([^>]+)>(.*?)</parameter>", text, re.DOTALL):
                    params[m.group(1).strip()] = m.group(2).strip()
                if params:
                    return params
            return None

        message = response.choices[0].message
        if message.tool_calls:
            call = message.tool_calls[0]
            parsed = _parse_params(call.function.arguments)
            if parsed:
                return parsed

        # Fallback to message content
        return _parse_params(message.content)
