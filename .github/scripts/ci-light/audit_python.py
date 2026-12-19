"""Reproduce an existing Linux dependency audit while retaining its inventory."""

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

EDITABLE = {"backend": ["-e", ".[dev]"], "worker": ["-e", "../backend", "-e", ".[dev]"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("lane", choices=EDITABLE)
    parser.add_argument("--classification", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    lane = args.lane
    root = Path.cwd()
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    head = os.environ["CANDIDATE_HEAD"]
    base = os.environ["CANDIDATE_BASE"]

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    selection = json.loads(args.classification.read_text(encoding="utf-8"))
    tree = git("rev-parse", "HEAD^{tree}")
    if (
        selection["route"] != "LIGHT"
        or selection["static_checks"]["result"] != "PASS"
        or (selection["base"], selection["head"], selection["tree"])
        != (base, head, tree)
        or git("rev-parse", "HEAD") != head
    ):
        raise RuntimeError("Python audit requires a verified LIGHT classification")
    if sys.platform != "linux" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Expected full-CI Linux Python 3.12 interpreter")
    if any(name.startswith("PIP_AUDIT_") for name in os.environ):
        raise RuntimeError("Unexpected audit policy override")

    cwd = root / lane
    pip = [sys.executable, "-m", "pip"]
    receipt = {
        "base": base,
        "head": head,
        "tree": tree,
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
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--format",
                "json",
                "--output",
                str(out / "audit.json"),
            ],
        )
    finally:
        receipt["elapsed_seconds"] = round(time.monotonic() - began, 3)
        (out / "runner-evidence.json").write_text(
            json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
