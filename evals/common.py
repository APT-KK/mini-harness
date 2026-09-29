"""Shared helpers: load tasks, set up a fresh workspace, grade with hidden tests."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TASKS_DIR = Path(__file__).parent / "tasks"


def load_tasks(selector: str = "all") -> list[dict]:
    tasks = []
    for d in sorted(TASKS_DIR.iterdir()):
        if not (d / "task.json").is_file():
            continue
        t = json.loads((d / "task.json").read_text())
        t["dir"] = d
        tasks.append(t)
    if selector != "all":
        wanted = [s.strip() for s in selector.split(",")]
        tasks = [t for t in tasks if any(t["id"].startswith(w) for w in wanted)]
    return tasks


def fresh_workspace(task: dict) -> Path:
    ws = Path(tempfile.mkdtemp(prefix=f"mh_{task['id']}_")) / "repo"
    shutil.copytree(task["dir"] / "repo", ws)
    return ws


def overlay(src: Path, dst: Path):
    for f in src.rglob("*"):
        if f.is_file():
            target = dst / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)


def tests_hash(ws: Path) -> str:
    h = hashlib.sha256()
    for f in sorted((ws / "tests").rglob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()


def grade(task: dict, ws: Path, sandbox: str = "none", runtime: str = "podman") -> tuple[bool, str]:
    """Run hidden grading tests the agent never saw. These import code the agent wrote,
    so with sandbox="container" they run in a fresh container, never on the host."""
    gdir = ws / "_grade"
    if gdir.exists():
        shutil.rmtree(gdir)
    shutil.copytree(task["dir"] / "grade", gdir)
    try:
        if sandbox == "container":
            from harness.sandbox import ContainerSandbox
            sb = ContainerSandbox(ws, runtime=runtime).start()
            try:
                code, out = sb.run("python -m pytest -q -p no:cacheprovider _grade", timeout=180)
            finally:
                sb.close()
        else:
            proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "_grade"],
                                  cwd=ws, capture_output=True, text=True, timeout=180)
            code, out = proc.returncode, proc.stdout + proc.stderr
    finally:
        shutil.rmtree(gdir, ignore_errors=True)
    return code == 0, out.strip()[-1500:]
