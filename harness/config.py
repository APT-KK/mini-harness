"""Harness configuration. Every knob here is something you can ablate in an eval."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

DEFAULT_RULES = Path(__file__).parent / "rules" / "AGENTS.md"


@dataclass
class HarnessConfig:
    model: str = field(default_factory=lambda: os.environ.get("OPENAI_MODEL", "gpt-5-mini"))
    max_steps: int = 30
    max_idle_turns: int = 3                # consecutive replies with no tool call before giving up

    # Hooks: deterministic guardrails around every tool call
    use_hooks: bool = True
    max_tool_output_chars: int = 8000      # truncation hook limit
    test_reminder_every: int = 3           # remind to run tests after N edits
    lint_on_edit: bool = True              # reject edits that introduce a Python syntax error
    protect_tests: bool = True             # block edits under tests/

    # Self-verification gate: finish() only succeeds if verify_cmd passes
    verify: bool = True
    max_verify_attempts: int = 3

    # Ratchet rules file injected into the system prompt
    use_rules: bool = True
    rules_path: str = str(DEFAULT_RULES)

    # Context management
    clear_tool_results: bool = False       # replace old tool outputs with stubs
    keep_recent_tool_results: int = 6

    # Retrieval strategy: "none" = pure just-in-time, "map" = file tree up front,
    # "full" = paste the whole repo into the prompt (the anti-pattern baseline)
    preload: str = "none"
    preload_full_max_chars: int = 120_000

    # How a failed tool call is fed back to the model.
    # "verbatim": keep the failed call's arguments in history + show the error (standard harness).
    # "abstract": remove the failed call's arguments from history and show only a
    #             harness-written description of the failure. Replicates the fix from
    #             "Feedback That Backfires" (arXiv 2608.23651).
    # "hint":     like "abstract", plus a harness-written hint built from the workspace (closest
    #             matching lines for a failed edit, similar file names for a missing file).
    #             Never echoes the model's own failed arguments. See harness/hints.py.
    failure_feedback: str = "verbatim"

    # Where agent commands (run_bash + verification) execute.
    # "none" = on the host; "container" = one locked-down container per run (harness/sandbox.py).
    sandbox: str = "none"
    container_runtime: str = "podman"
    container_image: str = "mini-harness-sandbox:latest"

    bash_timeout: int = 60
    checkpoint_path: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)
