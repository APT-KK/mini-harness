"""Measure how often the agent repeats a tool call that just failed.

Behavioural replication metric for "Feedback That Backfires: Why Small Language Model
Agents Repeat the Call They Just Watched Fail" (arXiv 2608.23651).

    python -m evals.repeat_rate results/<timestamp> [results/<other> ...]

For every failed tool call that is followed by another call in the same run:
  exact repeat     the very next call is identical (same tool, same full arguments)
  repeat within 3  an identical call appears in the next 3 calls
  same target      the next call uses the same tool on the same path (looser)

Traces written before args_hash existed fall back to comparing logged arguments,
which are truncated at 300 characters, so those numbers are approximate.
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from harness.trace import load_trace


def _sig(ev: dict) -> tuple:
    if ev.get("args_hash"):
        return (ev["name"], ev["args_hash"])
    return (ev["name"], json.dumps(ev.get("args", {}), sort_keys=True))


def _failed(ev: dict) -> bool:
    return bool(ev.get("failed") or ev.get("error") or ev.get("blocked"))


def _error_kind(ev: dict) -> str:
    err = ev.get("error") or ("blocked" if ev.get("blocked") else "unknown")
    return f"{ev['name']}: {err[:45]}"


def compute(trace_paths: list[Path]) -> dict:
    s = {"failures": 0, "exact": 0, "within3": 0, "same_target": 0,
         "by_kind": defaultdict(lambda: [0, 0])}  # kind -> [failures, exact repeats]
    for path in trace_paths:
        calls = [e for e in load_trace(path) if e["event"] == "tool_call"]
        for i, ev in enumerate(calls[:-1]):
            if not _failed(ev):
                continue
            nxt = calls[i + 1]
            s["failures"] += 1
            kind = s["by_kind"][_error_kind(ev)]
            kind[0] += 1
            if _sig(nxt) == _sig(ev):
                s["exact"] += 1
                kind[1] += 1
            if any(_sig(c) == _sig(ev) for c in calls[i + 1:i + 4]):
                s["within3"] += 1
            path_a = (ev.get("args") or {}).get("path")
            path_b = (nxt.get("args") or {}).get("path")
            if nxt["name"] == ev["name"] and path_a and path_a == path_b:
                s["same_target"] += 1
    return s


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.0f}%" if b else "-"


def main():
    dirs = sys.argv[1:]
    if not dirs:
        raise SystemExit("usage: python -m evals.repeat_rate RESULTS_DIR [RESULTS_DIR ...]")
    by_cfg: dict[str, list[Path]] = defaultdict(list)
    for d in dirs:
        for p in sorted((Path(d) / "traces").glob("*.jsonl")):
            by_cfg[p.name.split("__")[0]].append(p)

    print("| config | runs | failed calls | exact repeat | repeat within 3 | same tool + target |")
    print("|---|---|---|---|---|---|")
    all_kinds = Counter()
    kind_tables = {}
    for cfg, paths in sorted(by_cfg.items()):
        s = compute(paths)
        print(f"| {cfg} | {len(paths)} | {s['failures']} | {_pct(s['exact'], s['failures'])} | "
              f"{_pct(s['within3'], s['failures'])} | {_pct(s['same_target'], s['failures'])} |")
        kind_tables[cfg] = s["by_kind"]
        for k, (n, _) in s["by_kind"].items():
            all_kinds[k] += n

    print("\n## Exact-repeat rate by failure type (most common types)\n")
    cfgs = sorted(kind_tables)
    print("| failure type | " + " | ".join(cfgs) + " |")
    print("|---|" + "---|" * len(cfgs))
    for kind, _ in all_kinds.most_common(6):
        cells = []
        for c in cfgs:
            n, rep = kind_tables[c].get(kind, (0, 0))
            cells.append(f"{rep}/{n} ({_pct(rep, n)})" if n else "-")
        print(f"| {kind} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
