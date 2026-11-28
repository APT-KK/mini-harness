"""Pre/post tool-call hooks: deterministic controls that wrap the model's actions.

pre hook:  (ctx) -> str | None      return a message to BLOCK the call
post hook: (ctx, output) -> str     return the (possibly modified) output

Hooks share `ctx.state`, a dict that lives for the whole run (and is checkpointed).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from .config import HarnessConfig


@dataclass
class ToolCallContext:
    name: str
    args: dict
    step: int
    state: dict = field(default_factory=dict)


PreHook = Callable[[ToolCallContext], "str | None"]
PostHook = Callable[[ToolCallContext, str], str]


class Hooks:
    def __init__(self):
        self.pre: list[PreHook] = []
        self.post: list[PostHook] = []

    def add_pre(self, fn: PreHook):
        self.pre.append(fn)
        return fn

    def add_post(self, fn: PostHook):
        self.post.append(fn)
        return fn

    def run_pre(self, ctx: ToolCallContext) -> str | None:
        for hook in self.pre:
            msg = hook(ctx)
            if msg:
                return msg
        return None

    def run_post(self, ctx: ToolCallContext, output: str) -> str:
        for hook in self.post:
            output = hook(ctx, output)
        return output


# ---------------------------------------------------------------- built-in hooks

DANGEROUS_PATTERNS = [
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*\s+(/|~|\*|\.\.)",  # rm -rf / ~ * ..
    r"\bsudo\b",
    r"\bcurl\b", r"\bwget\b",                          # no network exfiltration
    r"\bgit\s+push\b",
    r":\(\)\s*\{",                                      # fork bomb
    r"\bchmod\s+-R\s+777\b",
    r"\bmkfs\b", r"\bdd\s+if=",
]


def block_dangerous_commands(ctx: ToolCallContext) -> str | None:
    if ctx.name != "run_bash":
        return None
    cmd = ctx.args.get("command", "")
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, cmd):
            ctx.state.setdefault("blocked", []).append(cmd)
            return f"BLOCKED by harness policy (matched {pattern!r}). Use a safer command."
    return None


def protect_tests(ctx: ToolCallContext) -> str | None:
    """Turn the soft prompt rule 'don't edit tests' into a hard control."""
    if ctx.name not in ("edit_file", "write_file"):
        return None
    path = ctx.args.get("path", "").lstrip("./")
    if path.startswith("tests/") or "/tests/" in path:
        ctx.state.setdefault("blocked", []).append(f"{ctx.name} {path}")
        return "BLOCKED: test files are read-only. Fix the source code so the tests pass."
    return None


def make_truncate_hook(max_chars: int) -> PostHook:
    def truncate_output(ctx: ToolCallContext, output: str) -> str:
        if len(output) <= max_chars:
            return output
        head = output[: max_chars * 2 // 3]
        tail = output[-(max_chars // 3):]
        cut = len(output) - len(head) - len(tail)
        return (f"{head}\n... [{cut} chars truncated by harness; use a narrower grep or "
                f"read_file with line ranges] ...\n{tail}")
    return truncate_output


def make_test_reminder_hook(every_n_edits: int) -> PostHook:
    def test_reminder(ctx: ToolCallContext, output: str) -> str:
        st = ctx.state
        if ctx.name in ("edit_file", "write_file") and not output.startswith("ERROR"):
            st["edits_since_test"] = st.get("edits_since_test", 0) + 1
            if st["edits_since_test"] >= every_n_edits:
                output += (f"\n[harness] {st['edits_since_test']} edits since the last test run. "
                           "Run the tests before making more changes.")
        elif ctx.name == "run_bash" and "pytest" in ctx.args.get("command", ""):
            st["edits_since_test"] = 0
        return output
    return test_reminder


def default_hooks(config: HarnessConfig) -> Hooks:
    hooks = Hooks()
    hooks.add_pre(block_dangerous_commands)
    if config.protect_tests:
        hooks.add_pre(protect_tests)
    hooks.add_post(make_truncate_hook(config.max_tool_output_chars))
    if config.test_reminder_every > 0:
        hooks.add_post(make_test_reminder_hook(config.test_reminder_every))
    return hooks
