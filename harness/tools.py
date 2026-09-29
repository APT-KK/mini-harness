"""Tools the model can call. Each one is designed for an LLM, not a human:
bounded output, line numbers, explicit hints when results are truncated,
and errors that tell the model what to do next."""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HARD_OUTPUT_CAP = 100_000  # absolute cap even with hooks off, so a run can't explode
MAX_READ_LINES = 300
IGNORED_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", ".mypy_cache"}


class ToolError(Exception):
    """Raised for recoverable tool failures; the message is shown to the model."""


class Workspace:
    def __init__(self, root: str | Path, sandbox=None):
        self.root = Path(root).resolve()
        self.sandbox = sandbox  # if set, run_bash executes inside it (see harness/sandbox.py)
        self.lint_python = True  # reject edits that would make a .py file fail to compile

    def resolve(self, p: str | None) -> Path:
        path = (self.root / (p or ".")).resolve()
        if path != self.root and self.root not in path.parents:
            raise ToolError(f"path '{p}' is outside the workspace; use paths relative to the repo root")
        return path

    def rel(self, path: Path) -> str:
        r = str(path.relative_to(self.root))
        return r if r else "."


def iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for f in sorted(filenames):
            yield Path(dirpath) / f


# ---------------------------------------------------------------- tools

def list_dir(ws: Workspace, path: str = ".", depth: int = 2) -> str:
    base = ws.resolve(path)
    if not base.is_dir():
        raise ToolError(f"not a directory: {path}")
    depth = max(1, min(int(depth), 4))
    lines: list[str] = []

    def walk(d: Path, level: int):
        for entry in sorted(d.iterdir(), key=lambda e: (e.is_file(), e.name)):
            if entry.name in IGNORED_DIRS:
                continue
            lines.append("  " * level + entry.name + ("/" if entry.is_dir() else ""))
            if entry.is_dir() and level + 1 < depth:
                walk(entry, level + 1)

    walk(base, 0)
    if len(lines) > 200:
        extra = len(lines) - 200
        lines = lines[:200] + [f"... ({extra} more entries; list a narrower path)"]
    return "\n".join(lines) or "(empty directory)"


def glob_files(ws: Workspace, pattern: str) -> str:
    matches = [ws.rel(p) for p in iter_files(ws.root)
               if fnmatch.fnmatch(ws.rel(p), pattern) or fnmatch.fnmatch(p.name, pattern)]
    if not matches:
        return "no files match"
    if len(matches) > 100:
        return "\n".join(matches[:100]) + f"\n... ({len(matches) - 100} more; use a narrower pattern)"
    return "\n".join(matches)


def grep(ws: Workspace, pattern: str, path: str = ".", file_glob: str | None = None,
         max_results: int = 50) -> str:
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ToolError(f"invalid regex: {e}")
    base = ws.resolve(path)
    files = [base] if base.is_file() else list(iter_files(base))
    max_results = max(1, min(int(max_results), 200))
    hits, total = [], 0
    for f in files:
        if file_glob and not fnmatch.fnmatch(f.name, file_glob):
            continue
        try:
            text = f.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                total += 1
                if len(hits) < max_results:
                    hits.append(f"{ws.rel(f)}:{i}: {line.strip()[:200]}")
    if not hits:
        return "no matches"
    header = f"{total} matches"
    if total > len(hits):
        header += f" (showing first {len(hits)}; refine the pattern or path)"
    return header + "\n" + "\n".join(hits)


def read_file(ws: Workspace, path: str, start_line: int = 1, end_line: int | None = None) -> str:
    f = ws.resolve(path)
    if not f.is_file():
        raise ToolError(f"file not found: {path}. Use list_dir or glob to find the right path.")
    lines = f.read_text(errors="replace").splitlines()
    total = len(lines)
    if total == 0:
        return f"{path} (empty file)"
    start = max(1, int(start_line))
    end = total if end_line is None else min(total, int(end_line))
    if start > total:
        raise ToolError(f"start_line {start} is past end of file ({total} lines)")
    note = ""
    if end - start + 1 > MAX_READ_LINES:
        end = start + MAX_READ_LINES - 1
        note = f"\n[showing {MAX_READ_LINES} lines max; call again with start_line={end + 1}]"
    body = "\n".join(f"{i:>5}  {lines[i - 1]}" for i in range(start, end + 1))
    return f"{path} (lines {start}-{end} of {total})\n{body}{note}"


def _flex_find(text_lines, old_lines):
    """Find a unique run of lines matching old_lines ignoring per-line leading/
    trailing whitespace. Returns (start, end_exclusive) or None for 0/>1 matches.
    Models often get the code right but mis-copy indentation."""
    n = len(old_lines)
    if n == 0:
        return None
    target = [l.strip() for l in old_lines]
    hits = [i for i in range(len(text_lines) - n + 1)
            if [l.strip() for l in text_lines[i:i + n]] == target]
    return (hits[0], hits[0] + n) if len(hits) == 1 else None


def _syntax_error(text: str, path: str) -> str | None:
    """Return a short description if `text` is not valid Python, else None."""
    try:
        compile(text, path, "exec")
    except SyntaxError as e:
        return f"{e.msg} at line {e.lineno}"
    return None


def _check_syntax(ws: Workspace, path: str, old_text: str | None, new_text: str):
    """Lint on edit (the SWE-agent ACI idea): refuse an edit that *introduces* a syntax
    error into a .py file. Edits to a file that was already broken are allowed, so the
    agent can still repair it."""
    if not (ws.lint_python and path.endswith(".py")):
        return
    err = _syntax_error(new_text, path)
    if err and (old_text is None or _syntax_error(old_text, path) is None):
        raise ToolError(f"edit rejected: it would make {path} invalid Python ({err}). "
                        "The file was not changed. Fix the indentation or syntax of your new text and retry.")


def edit_file(ws: Workspace, path: str, old_str: str, new_str: str) -> str:
    f = ws.resolve(path)
    if not f.is_file():
        raise ToolError(f"file not found: {path}")
    text = f.read_text()
    count = text.count(old_str)
    if count > 1:
        raise ToolError(f"old_str matches {count} times; include more surrounding lines so it is unique.")
    if count == 1:
        idx = text.index(old_str)
        new_text = text.replace(old_str, new_str, 1)
        _check_syntax(ws, path, text, new_text)
        f.write_text(new_text)
        first = text[:idx].count("\n") + 1
        last = first + new_str.count("\n")
        return f"edited {path}: lines {first}-{last} replaced"
    text_lines = text.split("\n")
    span = _flex_find(text_lines, old_str.split("\n"))
    if span is None:
        raise ToolError("old_str not found. Re-read the file and copy the exact text, including indentation.")
    start, end = span
    new_lines = new_str.split("\n")
    text_lines[start:end] = new_lines
    new_text = "\n".join(text_lines)
    _check_syntax(ws, path, text, new_text)
    f.write_text(new_text)
    return f"edited {path} (matched ignoring indentation): lines {start + 1}-{start + len(new_lines)} replaced"


def write_file(ws: Workspace, path: str, content: str, overwrite: bool = False) -> str:
    f = ws.resolve(path)
    if f.exists() and not overwrite:
        raise ToolError(f"{path} exists. Use edit_file for changes, or pass overwrite=true to replace it.")
    _check_syntax(ws, path, f.read_text() if f.is_file() else None, content)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    return f"wrote {path} ({content.count(chr(10)) + 1} lines)"


def _python_shim_env() -> dict:
    """Make `python` resolve to the interpreter running the harness."""
    shim = Path(tempfile.gettempdir()) / "mini_harness_bin"
    shim.mkdir(exist_ok=True)
    link = shim / "python"
    if not link.exists():
        try:
            link.symlink_to(sys.executable)
        except OSError:
            pass
    env = dict(os.environ)
    env["PATH"] = f"{shim}{os.pathsep}{env.get('PATH', '')}"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_bash(ws: Workspace, command: str, timeout: int = 60) -> str:
    if ws.sandbox is not None:
        code, out = ws.sandbox.run(command, timeout)
        if code == 124 and "timed out" in out:
            raise ToolError(f"command timed out after {timeout}s")
        return f"exit code: {code}\n{out.strip() or '(no output)'}"
    try:
        proc = subprocess.run(command, shell=True, cwd=ws.root, capture_output=True, text=True,
                              timeout=timeout, env=_python_shim_env())
    except subprocess.TimeoutExpired:
        raise ToolError(f"command timed out after {timeout}s")
    out = (proc.stdout or "") + (proc.stderr or "")
    return f"exit code: {proc.returncode}\n{out.strip() or '(no output)'}"


# ---------------------------------------------------------------- schemas

def _fn(name, description, properties, required):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required,
                       "additionalProperties": False}}}


TOOL_SCHEMAS = [
    _fn("list_dir", "List files and folders as a tree. Start here to orient yourself.",
        {"path": {"type": "string", "description": "Directory relative to repo root. Default '.'"},
         "depth": {"type": "integer", "description": "Tree depth 1-4. Default 2"}}, []),
    _fn("glob", "Find files by name pattern, e.g. '*.py' or 'src/**/config*'.",
        {"pattern": {"type": "string"}}, ["pattern"]),
    _fn("grep", "Search file contents with a Python regex. Returns file:line: text. "
                "Prefer this over reading whole files to find where something is defined or used.",
        {"pattern": {"type": "string"},
         "path": {"type": "string", "description": "File or directory to search. Default '.'"},
         "file_glob": {"type": "string", "description": "Only search files whose name matches, e.g. '*.py'"},
         "max_results": {"type": "integer", "description": "Default 50"}}, ["pattern"]),
    _fn("read_file", f"Read a file with line numbers. Reads at most {MAX_READ_LINES} lines; "
                     "use start_line/end_line to read only the part you need.",
        {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
        ["path"]),
    _fn("edit_file", "Replace one exact occurrence of old_str with new_str. old_str must match the file "
                     "exactly (including indentation) and be unique. Do not include line numbers.",
        {"path": {"type": "string"}, "old_str": {"type": "string"}, "new_str": {"type": "string"}},
        ["path", "old_str", "new_str"]),
    _fn("write_file", "Create a new file. Fails if the file exists unless overwrite is true.",
        {"path": {"type": "string"}, "content": {"type": "string"}, "overwrite": {"type": "boolean"}},
        ["path", "content"]),
    _fn("run_bash", "Run a shell command in the repo root, e.g. 'python -m pytest -q'. "
                    "Returns exit code and combined output.",
        {"command": {"type": "string"}}, ["command"]),
    _fn("finish", "Call when the task is complete. The harness may verify your work before accepting.",
        {"summary": {"type": "string", "description": "One or two sentences on what you changed"}},
        ["summary"]),
]

_DISPATCH = {
    "list_dir": list_dir, "glob": glob_files, "grep": grep, "read_file": read_file,
    "edit_file": edit_file, "write_file": write_file, "run_bash": run_bash,
}


ARG_ALIASES = {
    "old_string": "old_str", "new_string": "new_str",
    "oldstr": "old_str", "newstr": "new_str",
    "file_path": "path", "filename": "path", "file": "path",
}


def _normalize_args(args: dict) -> dict:
    """Map common parameter-name variants models use onto our tool signatures,
    so a call fails only when it is genuinely wrong, not merely worded differently.
    Found via trace analysis: models frequently send old_string/new_string."""
    return {ARG_ALIASES.get(k, k): v for k, v in args.items()}


def execute(ws: Workspace, name: str, args: dict, bash_timeout: int = 60) -> str:
    fn = _DISPATCH.get(name)
    if fn is None:
        raise ToolError(f"unknown tool '{name}'")
    args = _normalize_args(args)
    if name == "run_bash":
        args = {**args, "timeout": bash_timeout}
    try:
        out = fn(ws, **args)
    except TypeError as e:
        raise ToolError(f"bad arguments for {name}: {e}")
    if len(out) > HARD_OUTPUT_CAP:
        out = out[:HARD_OUTPUT_CAP] + f"\n[hard cap: output cut at {HARD_OUTPUT_CAP} chars]"
    return out
