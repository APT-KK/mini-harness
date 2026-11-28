"""The agent loop: model -> tool calls -> hooks -> results -> model, until finish() is accepted."""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, asdict
from pathlib import Path

from .config import HarnessConfig
from .hooks import Hooks, ToolCallContext, default_hooks
from .tools import TOOL_SCHEMAS, ToolError, Workspace, execute, iter_files, list_dir
from .hints import failure_hint
from .trace import Tracer
from .sandbox import SandboxError, make_sandbox
from .verify import run_verification

SYSTEM_PROMPT = """You are a coding agent working inside a repository. You act only through tools.

How to work:
1. Orient: list_dir, then grep/glob to find the code relevant to the task.
2. Read only what you need: read_file with line ranges, not whole large files.
3. Make minimal, targeted changes with edit_file.
4. Run the tests with run_bash (e.g. `python -m pytest -q`) and fix any failures.
5. Call finish with a short summary only when the task is done and tests pass.

All paths are relative to the repo root. Do not modify tests unless the task asks you to."""


def _hash(text: str) -> str:
    """Short stable fingerprint of a call's full arguments, used to detect exact repeats."""
    return hashlib.sha1(text.encode()).hexdigest()[:12]


@dataclass
class RunResult:
    status: str            # done | max_steps | verify_failed | no_action | error
    steps: int
    prompt_tokens: int
    completion_tokens: int
    summary: str
    verify_failures: int
    tool_calls: int
    tool_errors: int
    seconds: float

    def to_dict(self):
        return asdict(self)


class Agent:
    def __init__(self, llm, workspace: str | Path, config: HarnessConfig | None = None,
                 tracer: Tracer | None = None, hooks: Hooks | None = None,
                 verify_cmd: str | None = None):
        self.llm = llm
        self.ws = Workspace(workspace)
        self.cfg = config or HarnessConfig()
        self.ws.lint_python = self.cfg.lint_on_edit
        self.tracer = tracer or Tracer()
        if hooks is not None:
            self.hooks = hooks
        elif self.cfg.use_hooks:
            self.hooks = default_hooks(self.cfg)
        else:
            self.hooks = Hooks()
        self.verify_cmd = verify_cmd
        self._last_failure: dict | None = None

    # ------------------------------------------------------------ prompt building

    def build_system_prompt(self) -> str:
        parts = [SYSTEM_PROMPT]
        if self.cfg.use_rules and self.cfg.rules_path and Path(self.cfg.rules_path).is_file():
            rules = Path(self.cfg.rules_path).read_text().strip()
            if rules:
                parts.append("## Rules learned from past failures\n" + rules)
        if self.cfg.preload == "map":
            parts.append("## Repository map\n" + list_dir(self.ws, ".", depth=4))
        elif self.cfg.preload == "full":
            parts.append("## Full repository contents\n" + self._dump_repo())
        return "\n\n".join(parts)

    def _dump_repo(self) -> str:
        chunks, size = [], 0
        for f in iter_files(self.ws.root):
            try:
                text = f.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            block = f"### {self.ws.rel(f)}\n```\n{text}\n```"
            if size + len(block) > self.cfg.preload_full_max_chars:
                chunks.append("[repo dump truncated]")
                break
            chunks.append(block)
            size += len(block)
        return "\n\n".join(chunks)

    # ------------------------------------------------------------ context management

    def _clear_old_tool_results(self, messages: list[dict]) -> int:
        tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        cleared = 0
        for i in tool_idx[:-self.cfg.keep_recent_tool_results or None]:
            content = messages[i]["content"]
            if len(content) > 200 and not content.startswith("[cleared"):
                messages[i]["content"] = (f"[cleared by harness to save context: {len(content)} chars. "
                                          "Re-run the tool if you need this again.]")
                cleared += len(content)
        return cleared

    # ------------------------------------------------------------ checkpoints

    def _save_checkpoint(self, state: dict):
        if not self.cfg.checkpoint_path:
            return
        path = Path(self.cfg.checkpoint_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written checkpoint

    def _load_checkpoint(self) -> dict | None:
        p = self.cfg.checkpoint_path
        if p and Path(p).is_file():
            return json.loads(Path(p).read_text())
        return None

    # ------------------------------------------------------------ main loop

    def run(self, task: str, resume: bool = False) -> RunResult:
        """Start the execution sandbox (if any), run the loop, always tear the sandbox down."""
        sandbox = None
        if self.cfg.sandbox != "none":
            try:
                sandbox = make_sandbox(self.cfg.sandbox, self.ws.root, self.cfg.container_runtime,
                                       self.cfg.container_image).start()
            except SandboxError as e:
                self.tracer.log("sandbox_error", error=str(e))
                return RunResult("error", 0, 0, 0, f"sandbox: {e}", 0, 0, 0, 0.0)
            self.ws.sandbox = sandbox
            self.tracer.log("sandbox_start", kind=self.cfg.sandbox, name=getattr(sandbox, "name", None))
        try:
            return self._run(task, resume)
        finally:
            if sandbox is not None:
                sandbox.close()
                self.ws.sandbox = None

    def _run(self, task: str, resume: bool = False) -> RunResult:
        t0 = time.time()
        state = self._load_checkpoint() if resume else None
        if state:
            self.tracer.log("resume", step=state["step"])
        else:
            state = {
                "messages": [{"role": "system", "content": self.build_system_prompt()},
                             {"role": "user", "content": task}],
                "step": 0, "hook_state": {}, "prompt_tokens": 0, "completion_tokens": 0,
                "verify_failures": 0, "tool_calls": 0, "tool_errors": 0, "idle_turns": 0,
            }
            self.tracer.log("run_start", task=task, config=self.cfg.to_dict(),
                            system_prompt_chars=len(state["messages"][0]["content"]))

        messages = state["messages"]
        status, summary = "max_steps", ""

        while state["step"] < self.cfg.max_steps:
            state["step"] += 1
            step = state["step"]

            if self.cfg.clear_tool_results:
                cleared = self._clear_old_tool_results(messages)
                if cleared:
                    self.tracer.log("context_cleared", step=step, chars=cleared)

            t_llm = time.time()
            try:
                resp = self.llm.complete(messages, TOOL_SCHEMAS)
            except Exception as e:  # surface API failures as a run status, not a crash
                self.tracer.log("llm_error", step=step, error=repr(e))
                status, summary = "error", repr(e)
                break
            state["prompt_tokens"] += resp.prompt_tokens
            state["completion_tokens"] += resp.completion_tokens
            self.tracer.log("llm_call", step=step, prompt_tokens=resp.prompt_tokens,
                            completion_tokens=resp.completion_tokens,
                            latency=round(time.time() - t_llm, 2),
                            context_chars=sum(len(str(m.get("content") or "")) for m in messages),
                            text=(resp.content or "")[:500],
                            tool_calls=[tc.name for tc in resp.tool_calls])
            messages.append(resp.to_message())

            if not resp.tool_calls:
                state["idle_turns"] += 1
                text = resp.content or ""
                if "<tool_response>" in text:
                    reason = "fake_tool_response"
                    # Don't leave the model's imitation of a tool result in history.
                    messages[-1]["content"] = "(removed by harness: assistant wrote its own tool response)"
                    nudge = ("You wrote a tool response yourself. Tool results only come from the harness "
                             "after you call a tool. Call a tool now.")
                elif not text.strip():
                    reason = "empty"
                    nudge = "Your reply was empty. Call a tool to continue."
                else:
                    reason = "prose"
                    nudge = "Reply with a tool call, not prose."
                nudge += (' If the task is complete, call finish, for example '
                          '{"name": "finish", "arguments": {"summary": "what you changed"}}.')
                self.tracer.log("idle", step=step, reason=reason)
                if state["idle_turns"] >= self.cfg.max_idle_turns:
                    status = "no_action"
                    break
                messages.append({"role": "user", "content": nudge})
                self._save_checkpoint(state)
                continue
            state["idle_turns"] = 0

            finished = False
            for tc in resp.tool_calls:
                self._last_failure = None
                result, finished, summary = self._handle_call(tc, step, state)
                if self._last_failure and self.cfg.failure_feedback in ("abstract", "hint"):
                    result = self._abstract_failure(messages, tc, self._last_failure)
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
                if finished:
                    break
            self._save_checkpoint(state)

            if finished:
                status = "done"
                break
            if state["verify_failures"] >= self.cfg.max_verify_attempts:
                status = "verify_failed"
                break

        result = RunResult(status, state["step"], state["prompt_tokens"], state["completion_tokens"],
                           summary, state["verify_failures"], state["tool_calls"],
                           state["tool_errors"], round(time.time() - t0, 2))
        self.tracer.log("run_end", **result.to_dict(),
                        blocked=state["hook_state"].get("blocked", []))
        return result

    def _handle_call(self, tc, step: int, state: dict) -> tuple[str, bool, str]:
        """Returns (tool_result_text, finished, summary)."""
        state["tool_calls"] += 1
        t_tool = time.time()
        try:
            args = json.loads(tc.arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError("arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError) as e:
            state["tool_errors"] += 1
            self._last_failure = {"name": tc.name, "path": None, "error": f"arguments were not valid JSON ({e})"}
            self.tracer.log("tool_call", step=step, name=tc.name, error=f"bad json: {e}",
                            failed=True, args_hash=_hash(tc.arguments or ""))
            return f"ERROR: could not parse arguments as JSON ({e}). Retry with valid JSON.", False, ""

        if tc.name == "finish":
            return self._handle_finish(args, step, state)

        ctx = ToolCallContext(tc.name, args, step, state["hook_state"])
        blocked = self.hooks.run_pre(ctx)
        error = None
        if blocked:
            output = blocked
        else:
            try:
                output = execute(self.ws, tc.name, args, self.cfg.bash_timeout)
            except ToolError as e:
                error = str(e)
                output = f"ERROR: {e}"
            except Exception as e:  # never let a tool bug kill the run
                error = repr(e)
                output = f"ERROR: tool crashed: {e!r}"
        if error:
            state["tool_errors"] += 1
        raw_len = len(output)
        output = self.hooks.run_post(ctx, output)
        failed = bool(error or blocked)
        if failed:
            self._last_failure = {"name": tc.name, "path": args.get("path"), "args": args,
                                  "error": error or "blocked by harness policy"}

        self.tracer.log("tool_call", step=step, name=tc.name,
                        args={k: (v[:300] if isinstance(v, str) else v) for k, v in args.items()},
                        args_hash=_hash(json.dumps(args, sort_keys=True)), failed=failed,
                        blocked=bool(blocked), error=error, raw_chars=raw_len,
                        output_chars=len(output), latency=round(time.time() - t_tool, 3))
        return output, False, ""

    def _abstract_failure(self, messages: list[dict], tc, failure: dict) -> str:
        """Remove the failed call's arguments from history and return a harness-written
        description of the failure instead of the raw error next to the raw call.
        The paper finds the failed call's surface form in context is what drives repeats."""
        for msg in reversed(messages):
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                for call in msg["tool_calls"]:
                    if call["id"] == tc.id:
                        call["function"]["arguments"] = json.dumps(
                            {"note": "arguments of this failed call were removed by the harness"})
                break
        target = f" on {failure['path']}" if failure.get("path") else ""
        msg = (f"FAILED: your previous {failure['name']} call{target} did not work: {failure['error']} "
               "Its arguments were removed from the history. Do not retry the same thing; "
               "gather fresh information first, then try a different approach.")
        if self.cfg.failure_feedback == "hint":
            hint = failure_hint(self.ws, failure)
            if hint:
                msg += "\nHINT (written by the harness from the current workspace):\n" + hint
        return msg

    def _handle_finish(self, args: dict, step: int, state: dict) -> tuple[str, bool, str]:
        summary = str(args.get("summary", ""))
        if not (self.cfg.verify and self.verify_cmd):
            self.tracer.log("finish", step=step, summary=summary, verified=None)
            return "accepted", True, summary

        ok, out = run_verification(self.ws.root, self.verify_cmd, sandbox=self.ws.sandbox)
        self.tracer.log("verify", step=step, passed=ok, output_tail=out[-800:])
        if ok:
            self.tracer.log("finish", step=step, summary=summary, verified=True)
            return "accepted: verification passed", True, summary
        state["verify_failures"] += 1
        left = self.cfg.max_verify_attempts - state["verify_failures"]
        return (f"REJECTED: verification failed (`{self.verify_cmd}`), so the task is not done. "
                f"{left} attempt(s) left.\n--- output ---\n{out}\n--- end ---\n"
                "Fix the problem, re-run the tests, then call finish again."), False, ""
