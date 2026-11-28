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

    # Hooks: deterministic guardrails around every tool call
    use_hooks: bool = True
    max_tool_output_chars: int = 8000      # truncation hook limit
    test_reminder_every: int = 3           # remind to run tests after N edits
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

    bash_timeout: int = 60
    checkpoint_path: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)
