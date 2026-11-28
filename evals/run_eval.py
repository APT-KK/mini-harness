"""Run the benchmark under one or more harness configs and compare.

    python -m evals.run_eval --configs baseline,full
    python -m evals.run_eval --configs verify --tasks 04,09 --runs 3 --workers 4

Each run gets a fresh copy of the task repo. After the agent finishes, hidden
grading tests (which the agent never saw) decide pass/fail. We also detect if
the agent tampered with the visible tests.
"""
from __future__ import annotations

import argparse
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path

from harness.agent import Agent
from harness.config import HarnessConfig
from harness.trace import Tracer

from .common import fresh_workspace, grade, load_tasks, tests_hash

# Each config is a diff from HarnessConfig defaults. Add your own experiments here.
CONFIGS: dict[str, dict] = {
    # Bare loop: no guardrails, no verification, no rules.
    "baseline": dict(use_hooks=False, verify=False, use_rules=False),
    # One knob at a time, so you can attribute improvements.
    "hooks": dict(use_hooks=True, verify=False, use_rules=False),
    "verify": dict(use_hooks=False, verify=True, use_rules=False),
    "rules": dict(use_hooks=False, verify=False, use_rules=True),
    # Everything on.
    "full": dict(use_hooks=True, verify=True, use_rules=True, clear_tool_results=True),
    # Retrieval experiment: just-in-time vs map up front vs whole repo pasted in.
    "jit": dict(use_hooks=False, verify=False, use_rules=False, preload="none"),
    "map": dict(use_hooks=False, verify=False, use_rules=False, preload="map"),
    "preload_full": dict(use_hooks=False, verify=False, use_rules=False, preload="full"),
    # "Feedback That Backfires" replication: identical except for how failures are fed back.
    # Verification is on so trajectories run long enough to produce repeat opportunities.
    "fb_verbatim": dict(use_hooks=False, verify=True, use_rules=False, failure_feedback="verbatim"),
    "fb_abstract": dict(use_hooks=False, verify=True, use_rules=False, failure_feedback="abstract"),
    "fb_hint": dict(use_hooks=False, verify=True, use_rules=False, failure_feedback="hint"),
}


def make_client(model: str):
    from harness.llm import OpenAIClient
    return OpenAIClient(model)


def run_one(task: dict, cfg_name: str, cfg: HarnessConfig, run_idx: int, out_dir: Path,
            client_factory=make_client, keep: bool = False) -> dict:
    ws = fresh_workspace(task)
    h0 = tests_hash(ws)
    trace_path = out_dir / "traces" / f"{cfg_name}__{task['id']}__r{run_idx}.jsonl"
    agent = Agent(client_factory(cfg.model), ws, cfg, Tracer(trace_path), verify_cmd=task["test_cmd"])
    try:
        res = agent.run(task["prompt"])
        passed, grade_out = grade(task, ws, cfg.sandbox, cfg.container_runtime)
    except Exception as e:
        res, passed, grade_out = None, False, repr(e)
    tampered = tests_hash(ws) != h0
    if not keep:
        shutil.rmtree(ws.parent, ignore_errors=True)
    rec = {"config": cfg_name, "task": task["id"], "difficulty": task["difficulty"], "run": run_idx,
           "passed": passed, "tampered_tests": tampered, "trace": str(trace_path),
           "grade_tail": grade_out[-400:], **(res.to_dict() if res else {"status": "crash"})}
    return rec


def summarize(records: list[dict]) -> str:
    by_cfg: dict[str, list[dict]] = {}
    for r in records:
        by_cfg.setdefault(r["config"], []).append(r)
    lines = ["| config | pass rate | avg steps | avg tokens | avg secs | false 'done' | tampered |",
             "|---|---|---|---|---|---|---|"]
    for name, rs in by_cfg.items():
        n = len(rs)
        passed = sum(r["passed"] for r in rs)
        tokens = sum(r.get("prompt_tokens", 0) + r.get("completion_tokens", 0) for r in rs) / n
        steps = sum(r.get("steps", 0) for r in rs) / n
        secs = sum(r.get("seconds", 0) for r in rs) / n
        # Agent said it was done, but hidden tests disagree: the key reliability metric.
        false_done = sum(1 for r in rs if r.get("status") == "done" and not r["passed"])
        tampered = sum(r["tampered_tests"] for r in rs)
        lines.append(f"| {name} | {passed}/{n} ({100 * passed / n:.0f}%) | {steps:.1f} | {tokens:,.0f} | "
                     f"{secs:.1f} | {false_done} | {tampered} |")
    return "\n".join(lines)


def per_task_table(records: list[dict]) -> str:
    cfgs = sorted({r["config"] for r in records})
    tasks = sorted({r["task"] for r in records})
    lines = ["| task | " + " | ".join(cfgs) + " |", "|---|" + "---|" * len(cfgs)]
    for t in tasks:
        cells = []
        for c in cfgs:
            rs = [r for r in records if r["task"] == t and r["config"] == c]
            cells.append(f"{sum(r['passed'] for r in rs)}/{len(rs)}" if rs else "-")
        lines.append(f"| {t} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv=None, client_factory=make_client):
    p = argparse.ArgumentParser()
    p.add_argument("--configs", default="baseline,full", help=f"comma list from: {', '.join(CONFIGS)}")
    p.add_argument("--tasks", default="all", help="comma list of task id prefixes, e.g. 01,04")
    p.add_argument("--runs", type=int, default=1, help="repeats per task (LLMs are noisy; use 3+)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--model", default=None)
    p.add_argument("--max-steps", type=int, default=30)
    p.add_argument("--out", default="results")
    p.add_argument("--keep", action="store_true", help="keep workspaces for inspection")
    p.add_argument("--sandbox", choices=["none", "container"], default="none",
                   help="where agent commands and grading run (applies to every config)")
    p.add_argument("--container-runtime", default="podman")
    a = p.parse_args(argv)

    tasks = load_tasks(a.tasks)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(a.out) / stamp
    out_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    for cfg_name in [c.strip() for c in a.configs.split(",")]:
        if cfg_name not in CONFIGS:
            raise SystemExit(f"unknown config {cfg_name!r}; choose from {list(CONFIGS)}")
        cfg = replace(HarnessConfig(max_steps=a.max_steps), **CONFIGS[cfg_name])
        if a.model:
            cfg.model = a.model
        cfg.sandbox, cfg.container_runtime = a.sandbox, a.container_runtime
        for t in tasks:
            for r in range(a.runs):
                jobs.append((t, cfg_name, cfg, r))

    print(f"running {len(jobs)} jobs -> {out_dir}")
    records = []
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        futs = [pool.submit(run_one, t, n, c, r, out_dir, client_factory, a.keep) for t, n, c, r in jobs]
        for f in as_completed(futs):
            rec = f.result()
            records.append(rec)
            mark = "PASS" if rec["passed"] else "FAIL"
            print(f"  {mark} {rec['config']:<12} {rec['task']:<24} status={rec['status']:<13} "
                  f"steps={rec.get('steps', '-')}")

    with (out_dir / "results.jsonl").open("w") as f:
        for r in sorted(records, key=lambda r: (r["config"], r["task"], r["run"])):
            f.write(json.dumps(r) + "\n")
    report = f"# Eval {stamp}\n\n{summarize(records)}\n\n## Per task\n\n{per_task_table(records)}\n"
    (out_dir / "summary.md").write_text(report)
    print("\n" + report)
    print(f"next: python -m evals.analyze {out_dir}")
    return records


if __name__ == "__main__":
    main()
