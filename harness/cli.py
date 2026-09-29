"""Run the agent on any repo:

    python -m harness "fix the failing test in utils.py" --workspace ./myrepo --verify-cmd "python -m pytest -q"
"""
from __future__ import annotations

import argparse
import json

from .agent import Agent
from .config import HarnessConfig
from .llm import OpenAIClient
from .trace import Tracer


def main(argv=None):
    p = argparse.ArgumentParser(prog="harness", description="Minimal coding-agent harness")
    p.add_argument("task", help="What the agent should do")
    p.add_argument("--workspace", "-w", default=".", help="Repo the agent works in")
    p.add_argument("--model", default=None)
    p.add_argument("--max-steps", type=int, default=30)
    p.add_argument("--verify-cmd", default=None, help="Command that must pass before finish is accepted")
    p.add_argument("--no-hooks", action="store_true")
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--no-rules", action="store_true")
    p.add_argument("--clear-tool-results", action="store_true")
    p.add_argument("--preload", choices=["none", "map", "full"], default="none")
    p.add_argument("--failure-feedback", choices=["verbatim", "abstract"], default="verbatim")
    p.add_argument("--sandbox", choices=["none", "container"], default="none",
                   help="run agent commands on the host or in a locked-down container")
    p.add_argument("--container-runtime", default="podman")
    p.add_argument("--trace", default="results/trace.jsonl")
    p.add_argument("--checkpoint", default=None, help="Path to save state after each step")
    p.add_argument("--resume", action="store_true", help="Resume from --checkpoint")
    a = p.parse_args(argv)

    cfg = HarnessConfig(max_steps=a.max_steps, use_hooks=not a.no_hooks, verify=not a.no_verify,
                        use_rules=not a.no_rules, clear_tool_results=a.clear_tool_results,
                        preload=a.preload, checkpoint_path=a.checkpoint,
                        failure_feedback=a.failure_feedback, sandbox=a.sandbox,
                        container_runtime=a.container_runtime)
    if a.model:
        cfg.model = a.model

    agent = Agent(OpenAIClient(cfg.model), a.workspace, cfg, Tracer(a.trace), verify_cmd=a.verify_cmd)
    result = agent.run(a.task, resume=a.resume)
    print(json.dumps(result.to_dict(), indent=2))
    print(f"trace: {a.trace}")


if __name__ == "__main__":
    main()
