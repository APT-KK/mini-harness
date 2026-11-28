"""Sanity-check the benchmark itself: every task's hidden tests must FAIL on the
original code and PASS with the reference solution. Run this after adding tasks.

    python -m evals.check_tasks
"""
from __future__ import annotations

import shutil
import sys

from .common import fresh_workspace, grade, load_tasks, overlay


def main():
    bad = 0
    for t in load_tasks():
        ws = fresh_workspace(t)
        before, _ = grade(t, ws)
        overlay(t["dir"] / "solution", ws)
        after, out = grade(t, ws)
        ok = (not before) and after
        bad += not ok
        print(f"{'OK ' if ok else 'BAD'} {t['id']:<24} original={'pass' if before else 'fail'}  "
              f"solution={'pass' if after else 'fail'}")
        if not after:
            print(out)
        shutil.rmtree(ws.parent, ignore_errors=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
