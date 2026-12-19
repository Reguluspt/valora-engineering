from __future__ import annotations

import re
import subprocess
from pathlib import Path


ALLOWLIST = {
    "docs/index.md": "markdown",
    ".agents/skills/valora-session-handoff/SKILL.md": "skill",
    ".agents/skills/valora-session-handoff/agents/openai.yaml": "metadata",
    ".agents/skills/valora-session-handoff/references/continuity.md": "markdown",
}
HEX_SHA = re.compile(r"[0-9a-f]{40}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Repository:
    def __init__(self, directory: Path):
        self.directory = directory.resolve(strict=True)

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.directory), "--no-optional-locks", *args],
            capture_output=True,
            check=True,
        ).stdout

    def commit(self, sha):
        require(
            isinstance(sha, str) and HEX_SHA.fullmatch(sha), "Expected a full exact SHA"
        )
        require(
            self.git("rev-parse", "--verify", f"{sha}^{{commit}}").decode().strip()
            == sha,
            "Commit identity unavailable",
        )
        return sha

    def files(self, base, head):
        raw = self.git(
            "diff", "--raw", "--no-renames", "--no-ext-diff", "-z", base, head
        )
        pieces = raw.split(b"\0")
        require(pieces[-1] == b"" and len(pieces) % 2 == 1, "Incomplete Git diff")
        for offset in range(0, len(pieces) - 1, 2):
            fields = pieces[offset].decode("ascii").split()
            require(
                len(fields) == 5 and fields[0].startswith(":"), "Malformed Git diff"
            )
            yield {
                "path": pieces[offset + 1].decode("utf-8"),
                "before_mode": fields[0][1:],
                "after_mode": fields[1],
                "status": fields[4],
            }

    def text(self, sha, name):
        return self.git("show", f"{sha}:{name}").decode("utf-8")


def classification(repo, base, head):
    repo.commit(base)
    repo.commit(head)
    require(base != head, "Empty identity range")
    merge_bases = repo.git("merge-base", "--all", base, head).decode().splitlines()
    require(len(merge_bases) == 1, "Expected a unique merge base")
    merge_base = merge_bases[0]
    reasons = []
    if merge_base != base:
        reasons.append({"reason": "Candidate does not include the current base"})
    paths = list(repo.files(merge_base, head))
    require(
        paths and len({p["path"] for p in paths}) == len(paths),
        "Empty or duplicate change list",
    )
    for item in paths:
        name = item["path"]
        changed_regular = (item["status"], item["before_mode"], item["after_mode"]) in {
            ("A", "000000", "100644"),
            ("M", "100644", "100644"),
        }
        if not changed_regular or name not in ALLOWLIST:
            reasons.append(
                {
                    "path": name,
                    "reason": "Outside static allowlist or file-mode/status scope",
                }
            )
    return {
        "route": "FULL" if reasons else "LIGHT",
        "base": base,
        "merge_base": merge_base,
        "head": head,
        "tree": repo.git("rev-parse", f"{head}^{{tree}}").decode().strip(),
        "paths": paths,
        "full_route_reasons": reasons,
    }
