"""Model clients. The agent only depends on `complete(messages, tools) -> LLMResponse`,
so swapping providers (or a scripted fake for tests) touches nothing else."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string from the model


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def to_message(self) -> dict:
        msg: dict = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.name, "arguments": tc.arguments}}
                for tc in self.tool_calls
            ]
        return msg


class OpenAIClient:
    def __init__(self, model: str, max_retries: int = 4):
        import openai  # imported lazily so tests run without the SDK configured
        self._openai = openai
        self.client = openai.OpenAI()  # reads OPENAI_API_KEY
        self.model = model
        self.max_retries = max_retries

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        retryable = (self._openai.RateLimitError, self._openai.APIConnectionError,
                     self._openai.APITimeoutError, self._openai.InternalServerError)
        for attempt in range(self.max_retries):
            try:
                resp = self.client.chat.completions.create(
                    model=self.model, messages=messages, tools=tools, tool_choice="auto")
                break
            except retryable:
                if attempt == self.max_retries - 1:
                    raise
                time.sleep(2 ** attempt)
        msg = resp.choices[0].message
        calls = [ToolCall(tc.id, tc.function.name, tc.function.arguments or "{}")
                 for tc in (msg.tool_calls or [])]
        usage = resp.usage
        return LLMResponse(msg.content, calls,
                           usage.prompt_tokens if usage else 0,
                           usage.completion_tokens if usage else 0)


class FakeClient:
    """Scripted client for offline tests. Each item is an LLMResponse or a
    callable(messages) -> LLMResponse."""

    def __init__(self, script: list):
        self.script = list(script)
        self.calls = 0

    def complete(self, messages, tools) -> LLMResponse:
        if not self.script:
            raise RuntimeError("FakeClient script exhausted")
        item = self.script.pop(0)
        self.calls += 1
        return item(messages) if callable(item) else item


def call(name: str, _id: str | None = None, **args) -> LLMResponse:
    """Helper: a response containing a single tool call."""
    return LLMResponse(None, [ToolCall(_id or f"call_{name}_{id(args)}", name, json.dumps(args))],
                       prompt_tokens=100, completion_tokens=20)
