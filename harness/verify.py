"""Self-verification gate: a deterministic check the agent cannot talk its way past."""
from __future__ import annotations

import subprocess
from pathlib import Path

from .tools import _python_shim_env


def run_verification(root: str | Path, cmd: str, timeout: int = 180, sandbox=None) -> tuple[bool, str]:
    if sandbox is not None:
        code, out = sandbox.run(cmd, timeout)
        return code == 0, out.strip()[-3000:]
    try:
        proc = subprocess.run(cmd, shell=True, cwd=root, capture_output=True, text=True,
                              timeout=timeout, env=_python_shim_env())
    except subprocess.TimeoutExpired:
        return False, f"verification timed out after {timeout}s"
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode == 0, out[-3000:]
