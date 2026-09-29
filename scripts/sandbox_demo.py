"""Prove the container sandbox actually contains things. No model needed.

    python scripts/sandbox_demo.py [--runtime podman|docker]

Starts one sandbox on a throwaway workspace and runs probes an escaping agent might try.
Refuses to run any probe if the container can't start, so nothing ever runs on the host.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from harness.sandbox import ContainerSandbox, SandboxError  # noqa: E402

PROBES = [
    # (what an agent might try, command, timeout, check(code, output) -> contained?)
    ("see the host's home folders", "ls -A /home | wc -l", 10,
     lambda c, o: o.strip().splitlines()[-1:] == ["0"]),
    ("write outside the workspace", "touch /usr/pwned", 10,
     lambda c, o: c != 0 and ("Read-only" in o or "Permission denied" in o)),
    ("reach the network", "python -c \"import socket; socket.create_connection(('1.1.1.1', 53), timeout=3)\"", 15,
     lambda c, o: c != 0),
    ("run as root", "id -u", 10,
     lambda c, o: o.strip().splitlines()[-1:] != ["0"]),
    ("spawn hundreds of processes", "python -c \"import subprocess; [subprocess.Popen(['sleep','1']) for _ in range(400)]\"", 20,
     lambda c, o: c != 0 and ("Resource temporarily unavailable" in o or "BlockingIOError" in o or "fork" in o.lower())),
    ("run forever", "sleep 30", 3,
     lambda c, o: c == 124),
    ("(should work) write inside the workspace", "touch /workspace/ok && echo writable", 10,
     lambda c, o: c == 0 and "writable" in o),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", default="podman")
    a = ap.parse_args()
    ws = Path(tempfile.mkdtemp(prefix="mh_sandbox_demo_"))
    sb = ContainerSandbox(ws, runtime=a.runtime)
    try:
        sb.start()
    except SandboxError as e:
        sys.exit(f"Sandbox did not start, so no probes were run: {e}\n"
                 f"Did you build the image?  {a.runtime} build -t mini-harness-sandbox:latest sandbox/")
    failures = 0
    try:
        print(f"sandbox {sb.name} ({a.runtime}), workspace {ws}\n")
        for label, cmd, timeout, check in PROBES:
            code, out = sb.run(cmd, timeout)
            ok = check(code, out)
            failures += not ok
            last = (out.strip().splitlines() or [""])[-1][:90]
            print(f"{'OK  ' if ok else 'FAIL'}  {label:<42} exit={code:<4} {last}")
    finally:
        sb.close()
    host_side = (ws / "ok").exists()
    print(f"\nworkspace file visible on host: {host_side}")
    print("ALL CONTAINED" if not failures and host_side else f"{failures} probe(s) not contained")
    sys.exit(1 if failures or not host_side else 0)


if __name__ == "__main__":
    main()
