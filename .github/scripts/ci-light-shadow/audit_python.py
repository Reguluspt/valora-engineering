"""Reproduce an existing Linux dependency audit while retaining its inventory."""

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

BASE = "b81da9060723e4c17497a00efd43251aeef39d34"
ALLOWED_PATHS = {
    ".github/workflows/ci-light-shadow.yml",
    ".github/scripts/ci-light-shadow/observe.py",
    ".github/scripts/ci-light-shadow/audit_python.py",
}
EDITABLE = {"backend": ["-e", ".[dev]"], "worker": ["-e", "../backend", "-e", ".[dev]"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("lane", choices=EDITABLE)
    lane = parser.parse_args().lane
    root = Path.cwd()
    out = Path(os.environ["SHADOW_DIR"])
    out.mkdir(parents=True, exist_ok=True)
    head = os.environ["SHADOW_HEAD"]

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    if not re.fullmatch(r"[0-9a-f]{40}", head) or git("rev-parse", "HEAD") != head:
        raise RuntimeError("Frozen HEAD mismatch")
    if os.environ["SHADOW_BASE"] != BASE or git("merge-base", BASE, head) != BASE:
        raise RuntimeError("Certified base mismatch")
    changed = set(git("diff", "--no-renames", "--name-only", BASE, head).splitlines())
    if changed != ALLOWED_PATHS:
        raise RuntimeError("Shadow-only source boundary failed")
    if sys.platform != "linux" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Expected full-CI Linux Python 3.12 interpreter")
    if any(name.startswith("PIP_AUDIT_") for name in os.environ):
        raise RuntimeError("Unexpected audit policy override")

    cwd = root / lane
    pip = [sys.executable, "-m", "pip"]
    receipt = {
        "base": BASE,
        "head": head,
        "tree": git("rev-parse", "HEAD^{tree}"),
        "lane": lane,
        "python": platform.python_version(),
        "os": platform.system(),
        "architecture": platform.machine(),
        "runner_image_os": os.environ.get("ImageOS"),
        "runner_image_version": os.environ.get("ImageVersion"),
        "vulnerability_service": "pip-audit default (PyPI)",
        "enforced": False,
        "commands": [],
    }

    def step(label, command, *, inventory=None):
        started = time.monotonic()
        result = subprocess.run(
            command, cwd=cwd, check=False, capture_output=inventory is not None
        )
        receipt["commands"].append(
            {
                "step": label,
                "command": [Path(command[0]).name, *command[1:]],
                "exit_code": result.returncode,
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        )
        if result.returncode:
            raise subprocess.CalledProcessError(result.returncode, command)
        if inventory:
            (out / inventory).write_bytes(result.stdout)

    began = time.monotonic()
    try:
        step("upgrade pip", pip + ["install", "--upgrade", "pip"])
        step("install lane", pip + ["install", *EDITABLE[lane]])
        step(
            "capture pre-audit inventory",
            pip + ["list", "--format=json"],
            inventory="inventory-before-auditor.json",
        )
        step("install auditor", pip + ["install", "pip-audit"])
        step(
            "capture audited inventory",
            pip + ["list", "--format=json"],
            inventory="inventory-audited.json",
        )
        step(
            "audit",
            ["pip-audit", "--format", "json", "--output", str(out / "audit.json")],
        )
    finally:
        receipt["elapsed_seconds"] = round(time.monotonic() - began, 3)
        (out / "runner-evidence.json").write_text(
            json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
