"""Model clients. The agent only depends on `complete(messages, tools) -> LLMResponse`,
so swapping providers (or a scripted fake for tests) touches nothing else."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

# Tools the harness exposes. Used to recognise tool calls that a model prints as
# plain text instead of returning in the structured tool_calls field.
KNOWN_TOOLS = {"list_dir", "glob", "grep", "read_file", "edit_file",
               "write_file", "run_bash", "finish"}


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


def _iter_json_objects(text: str):
    """Yield top-level JSON objects embedded in text: a single object, a JSON
    array of them, or several newline-delimited objects."""
    text = text.strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            yield from (o for o in parsed if isinstance(o, dict))
            return
        if isinstance(parsed, dict):
            yield parsed
            return
    except json.JSONDecodeError:
        pass
    depth, start = 0, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    obj = json.loads(text[start:i + 1])
                    if isinstance(obj, dict):
                        yield obj
                except json.JSONDecodeError:
                    pass
                start = None


def recover_tool_calls(content: str | None) -> list[ToolCall]:
    """Recover tool calls that a model emitted as JSON text in the message body
    instead of the structured tool_calls field (common with open models via
    Ollama). Only objects naming a known tool are accepted, so ordinary prose
    that happens to contain braces is ignored."""
    if not content:
        return []
    blocks = re.findall(r"```(?:json|tool_call|tool_calls)?\s*(.*?)```", content, re.DOTALL) or [content]
    calls: list[ToolCall] = []
    for block in blocks:
        for obj in _iter_json_objects(block):
            name = obj.get("name") or obj.get("tool")
            if name is None and set(obj) == {"summary"}:
                # Model emitted finish's arguments without naming the tool (seen with qwen 7B).
                name, obj = "finish", {"arguments": obj}
            if name not in KNOWN_TOOLS:
                continue
            args = obj.get("arguments", obj.get("parameters", {}))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append(ToolCall(f"recovered_{len(calls)}", name, json.dumps(args)))
    return calls


class OpenAIClient:
    def __init__(self, model: str, max_retries: int = 4):
        import openai  # imported lazily so tests run without the SDK configured
        self._openai = openai
        self.client = openai.OpenAI()  # reads OPENAI_API_KEY / OPENAI_BASE_URL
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
        content = msg.content
        calls = [ToolCall(tc.id, tc.function.name, tc.function.arguments or "{}")
                 for tc in (msg.tool_calls or [])]
        if not calls:
            # Model may have printed tool calls as text instead of using the
            # structured field; recover them and drop the raw JSON from history.
            recovered = recover_tool_calls(content)
            if recovered:
                calls, content = recovered, None
        usage = resp.usage
        return LLMResponse(content, calls,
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
        resp = item(messages) if callable(item) else item
        # Mirror a real provider client: recover tool calls printed as text.
        if not resp.tool_calls:
            recovered = recover_tool_calls(resp.content)
            if recovered:
                resp.tool_calls = recovered
                resp.content = None
        return resp


def call(name: str, _id: str | None = None, **args) -> LLMResponse:
    """Helper: a response containing a single tool call."""
    return LLMResponse(None, [ToolCall(_id or f"call_{name}_{id(args)}", name, json.dumps(args))],
                       prompt_tokens=100, completion_tokens=20)
