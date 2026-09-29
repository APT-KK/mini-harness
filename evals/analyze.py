"""Turn traces into a failure analysis: the input to your next harness change.

    python -m evals.analyze results/20261129-101500
    python -m evals.analyze results/run_a results/run_b      # compare several runs
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from harness.trace import load_trace

from .run_eval import per_task_table, summarize


def load_records(dirs: list[str]) -> list[dict]:
    recs = []
    for d in dirs:
        f = Path(d) / "results.jsonl"
        recs += [json.loads(line) for line in f.read_text().splitlines() if line.strip()]
    return recs


def failure_breakdown(records: list[dict]) -> str:
    out = []
    for cfg in sorted({r["config"] for r in records}):
        rs = [r for r in records if r["config"] == cfg]
        fails = [r for r in rs if not r["passed"]]
        out.append(f"### {cfg}: {len(fails)} failures")
        if not fails:
            continue
        cats = Counter()
        tool_errors = Counter()
        tool_usage = Counter()
        blocked = []
        verify_rejections = 0
        for r in fails:
            st = r.get("status")
            if st == "done":
                cats["claimed done, hidden tests failed"] += 1
            elif st == "max_steps":
                cats["ran out of steps"] += 1
            elif st == "verify_failed":
                cats["could not pass visible tests"] += 1
            else:
                cats[f"status={st}"] += 1
            if r.get("tampered_tests"):
                cats["edited the tests"] += 1
            tp = Path(r["trace"])
            if not tp.is_file():
                continue
            for ev in load_trace(tp):
                if ev["event"] == "tool_call":
                    tool_usage[ev["name"]] += 1
                    if ev.get("error"):
                        tool_errors[f"{ev['name']}: {ev['error'][:70]}"] += 1
                elif ev["event"] == "verify" and not ev["passed"]:
                    verify_rejections += 1
                elif ev["event"] == "run_end":
                    blocked += ev.get("blocked", [])
        out.append("Failure categories:")
        out += [f"- {k}: {v}" for k, v in cats.most_common()]
        if tool_errors:
            out.append("Top tool errors (fix these with better tool design or descriptions):")
            out += [f"- {k} (x{v})" for k, v in tool_errors.most_common(8)]
        out.append("Tool usage in failed runs: " + ", ".join(f"{k}={v}" for k, v in tool_usage.most_common()))
        if verify_rejections:
            out.append(f"Verification gate rejected finish {verify_rejections} times")
        if blocked:
            out.append("Blocked by hooks: " + "; ".join(blocked[:5]))
        out.append("Failed runs: " + ", ".join(f"{r['task']}(r{r['run']})" for r in fails))
        out.append("")
    return "\n".join(out)


def token_profile(records: list[dict]) -> str:
    """Where context goes: average context size at each step, per config."""
    per_cfg = defaultdict(lambda: defaultdict(list))
    for r in records:
        tp = Path(r["trace"])
        if not tp.is_file():
            continue
        for ev in load_trace(tp):
            if ev["event"] == "llm_call":
                per_cfg[r["config"]][ev["step"]].append(ev.get("prompt_tokens", 0))
    lines = ["| config | step 1 prompt tokens | step 5 | step 10 | peak |", "|---|---|---|---|---|"]
    for cfg, steps in sorted(per_cfg.items()):
        avg = {s: sum(v) / len(v) for s, v in steps.items()}
        cell = lambda s: f"{avg[s]:,.0f}" if s in avg else "-"
        lines.append(f"| {cfg} | {cell(1)} | {cell(5)} | {cell(10)} | {max(avg.values()):,.0f} |")
    return "\n".join(lines)


def main():
    dirs = sys.argv[1:]
    if not dirs:
        raise SystemExit("usage: python -m evals.analyze RESULTS_DIR [RESULTS_DIR ...]")
    recs = load_records(dirs)
    print("## Summary\n")
    print(summarize(recs))
    print("\n## Per task\n")
    print(per_task_table(recs))
    print("\n## Context growth\n")
    print(token_profile(recs))
    print("\n## Failure analysis\n")
    print(failure_breakdown(recs))


if __name__ == "__main__":
    main()
