"""Harness-written failure hints for failure_feedback="hint".

Extension of the abstract-feedback fix from "Feedback That Backfires" (arXiv 2608.23651).
Abstract feedback removes the failed call from context, so the model has nothing wrong to copy,
but it also loses information it could have used. A hint puts back the useful part: the file's
REAL text (closest match, close file names), never the model's own wrong arguments.
"""
from __future__ import annotations

import difflib
import os

MAX_HINT_LINES = 12
MIN_SIMILARITY = 0.35
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv"}


def closest_window(text_lines: list[str], target_lines: list[str]) -> tuple[int, int, float]:
    """Best-matching window of the file for the text the model tried to match.
    Returns (start index, window length, similarity 0..1). Indentation is ignored."""
    n = max(1, min(len(target_lines), MAX_HINT_LINES))
    target = "\n".join(l.strip() for l in target_lines[:n])
    best, best_i = -1.0, 0
    for i in range(max(1, len(text_lines) - n + 1)):
        cand = "\n".join(l.strip() for l in text_lines[i:i + n])
        sm = difflib.SequenceMatcher(None, target, cand, autojunk=False)
        if sm.real_quick_ratio() <= best or sm.quick_ratio() <= best:
            continue
        r = sm.ratio()
        if r > best:
            best, best_i = r, i
    return best_i, n, max(best, 0.0)


def _numbered(lines: list[str], start: int) -> str:
    return "\n".join(f"{start + k:>5}  {line}" for k, line in enumerate(lines))


def _workspace_files(root) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith("_")]
        for f in filenames:
            out.append(os.path.relpath(os.path.join(dirpath, f), root))
    return sorted(out)


def failure_hint(ws, failure: dict) -> str | None:
    """Return a hint built from the workspace, or None if there is nothing useful to add."""
    name, err, args = failure.get("name"), failure.get("error") or "", failure.get("args") or {}
    path = args.get("path") if isinstance(args, dict) else None

    if "file not found" in err and path:
        files = _workspace_files(ws.root)
        close = difflib.get_close_matches(path, files, n=3, cutoff=0.4)
        base = os.path.basename(path)
        close += [f for f in difflib.get_close_matches(base, [os.path.basename(f) for f in files], n=3, cutoff=0.6)
                  if f not in close and f in files]
        if close:
            return "Files that do exist with similar names: " + ", ".join(dict.fromkeys(close))
        return None

    if name != "edit_file" or not path:
        return None
    try:
        f = ws.resolve(path)
        text_lines = f.read_text().split("\n")
    except Exception:
        return None
    old = args.get("old_str")
    if not isinstance(old, str) or not old.strip():
        return None

    if err.startswith("old_str not found"):
        i, n, score = closest_window(text_lines, old.split("\n"))
        if score < MIN_SIMILARITY:
            return f"No part of {path} closely resembles the text you tried to replace. Read the file first."
        return (f"The closest matching text currently in {path} is lines {i + 1}-{i + n}:\n"
                f"{_numbered(text_lines[i:i + n], i + 1)}\n"
                "If this is the code you meant, copy old_str from these lines exactly, including indentation.")

    if err.startswith("old_str matches"):
        first = next((l for l in old.split("\n") if l.strip()), "").strip()
        hits = [k + 1 for k, l in enumerate(text_lines) if first and first in l][:6]
        if hits:
            return (f"In {path}, that text starts on lines {', '.join(map(str, hits))}. "
                    "Include neighbouring lines so old_str matches only one place.")
    return None
