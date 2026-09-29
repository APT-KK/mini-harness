"""Execution sandboxes for commands the agent runs (run_bash and the verification gate).

LocalSandbox      runs on the host, in the workspace folder (the original behaviour).
ContainerSandbox  one locked-down container per run; the workspace is bind-mounted at
                  /workspace and every command runs inside it via `exec`.

Only command execution is sandboxed. File tools (read/edit/grep) work on the mounted
workspace folder from the host, and the model server (Ollama) stays on the host.

Container hardening:
  --network none                  no network access, so no exfiltration or downloads
  --read-only + tmpfs /tmp        root filesystem is immutable; only /workspace and /tmp are writable
  --cap-drop ALL                  no Linux capabilities
  --security-opt no-new-privileges
  --memory / --cpus / --pids-limit   bounded resources; a fork bomb hits the pid limit
  rootless podman + --userns=keep-id  container user = your user, never real root on the host
  timeout per command             enforced inside the container, not just client-side
"""
from __future__ import annotations

import os
import shlex
import subprocess
import uuid
from pathlib import Path

DEFAULT_IMAGE = "mini-harness-sandbox:latest"


class SandboxError(Exception):
    pass


class LocalSandbox:
    """Runs commands on the host. No isolation beyond the hooks and path checks."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def start(self):
        return self

    def run(self, command: str, timeout: int = 60) -> tuple[int, str]:
        from .tools import _python_shim_env  # local import avoids a cycle
        try:
            proc = subprocess.run(command, shell=True, cwd=self.root, capture_output=True,
                                  text=True, timeout=timeout, env=_python_shim_env())
        except subprocess.TimeoutExpired:
            return 124, f"command timed out after {timeout}s"
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def close(self):
        pass


class ContainerSandbox:
    def __init__(self, root: str | Path, runtime: str = "podman", image: str = DEFAULT_IMAGE,
                 memory: str = "1g", cpus: str = "2", pids: int = 256):
        self.root = Path(root).resolve()
        self.runtime = runtime
        self.image = image
        self.memory, self.cpus, self.pids = memory, cpus, pids
        self.name = f"mh-{uuid.uuid4().hex[:10]}"
        self.started = False

    def start_command(self) -> list[str]:
        cmd = [self.runtime, "run", "-d", "--rm", "--name", self.name,
               "--init", "--network", "none",
               "--read-only", "--tmpfs", "/tmp:rw,size=256m",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--memory", self.memory, "--cpus", self.cpus, "--pids-limit", str(self.pids),
               "-v", f"{self.root}:/workspace:Z", "-w", "/workspace",
               "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1"]
        if Path(self.runtime).name == "podman":
            cmd += ["--userns=keep-id"]            # files the container writes stay owned by you
        else:
            cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
        return cmd + [self.image, "sleep", "infinity"]

    def start(self):
        try:
            proc = subprocess.run(self.start_command(), capture_output=True, text=True, timeout=120)
        except FileNotFoundError:
            raise SandboxError(f"container runtime '{self.runtime}' not found")
        except subprocess.TimeoutExpired:
            raise SandboxError("container took too long to start")
        if proc.returncode != 0:
            raise SandboxError(f"container failed to start: {(proc.stderr or proc.stdout).strip()[:300]}")
        self.started = True
        return self

    def run(self, command: str, timeout: int = 60) -> tuple[int, str]:
        if not self.started:
            raise SandboxError("sandbox not started")
        inner = f"timeout -k 5 {int(timeout)} sh -c {shlex.quote(command)}"
        try:
            proc = subprocess.run([self.runtime, "exec", self.name, "sh", "-c", inner],
                                  capture_output=True, text=True, timeout=timeout + 15)
        except subprocess.TimeoutExpired:
            return 124, f"command timed out after {timeout}s"
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode == 124:
            out += f"\ncommand timed out after {timeout}s"
        return proc.returncode, out

    def close(self):
        if self.started:
            subprocess.run([self.runtime, "rm", "-f", self.name], capture_output=True, timeout=60)
            self.started = False


def make_sandbox(kind: str, root: str | Path, runtime: str = "podman", image: str = DEFAULT_IMAGE):
    if kind == "container":
        return ContainerSandbox(root, runtime=runtime, image=image)
    if kind == "none":
        return LocalSandbox(root)
    raise ValueError(f"unknown sandbox {kind!r}; use 'none' or 'container'")
