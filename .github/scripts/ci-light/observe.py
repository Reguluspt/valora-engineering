from __future__ import annotations

import argparse
import json
import posixpath
import re
import subprocess
import time
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import yaml
from markdown_it import MarkdownIt

ALLOWLIST = {
    "docs/index.md": "markdown",
    ".agents/skills/valora-session-handoff/SKILL.md": "skill",
    ".agents/skills/valora-session-handoff/agents/openai.yaml": "metadata",
    ".agents/skills/valora-session-handoff/references/continuity.md": "markdown",
}
HEX_SHA = re.compile(r"[0-9a-f]{40}")
SECRETS = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{30,}|"
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"
)
MARKDOWN = MarkdownIt()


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


def yaml_mapping(text):
    class UniqueLoader(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        pairs = loader.construct_pairs(node)
        require(
            all(isinstance(key, str) for key, _ in pairs), "YAML keys must be strings"
        )
        result = dict(pairs)
        require(len(result) == len(pairs), "Duplicate YAML keys")
        return result

    UniqueLoader.add_constructor("tag:yaml.org,2002:map", mapping)
    result = yaml.load(text, Loader=UniqueLoader)
    require(isinstance(result, dict), "Expected YAML mapping")
    return result


def schema(kind, name, source):
    if kind == "metadata":
        metadata = yaml_mapping(source)
        require(
            set(metadata) == {"interface"} and isinstance(metadata["interface"], dict),
            "Invalid skill metadata schema",
        )
        fields = metadata["interface"]
        require(
            {"display_name", "short_description"}
            <= set(fields)
            <= {"display_name", "short_description", "default_prompt"}
            and all(
                isinstance(value, str) and value.strip() for value in fields.values()
            ),
            "Invalid skill metadata fields",
        )
    elif kind == "skill":
        require(
            source.startswith("---\n") and "\n---\n" in source[4:],
            "Missing frontmatter",
        )
        metadata = yaml_mapping(source[4:].split("\n---\n", 1)[0])
        require(
            set(metadata) == {"name", "description"},
            "Invalid SKILL frontmatter fields",
        )
        require(
            metadata["name"] == PurePosixPath(name).parent.name
            and isinstance(metadata["description"], str)
            and metadata["description"].strip(),
            "Invalid SKILL name or description",
        )


def markdown_parts(text):
    tokens = MARKDOWN.parse(text)
    urls = set()
    headings = set()
    seen = {}
    snippets = set()
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            label = re.sub(r"[^\w -]", "", tokens[index + 1].content.lower()).replace(
                " ", "-"
            )
            count = seen.get(label, 0)
            headings.add(label if not count else f"{label}-{count}")
            seen[label] = count + 1
        if token.type == "fence" and token.info.strip().lower() == "json":
            snippets.add(token.content)
        for child in token.children or ():
            if child.type == "link_open":
                urls.add(child.attrGet("href"))
            elif child.type == "image":
                urls.add(child.attrGet("src"))
    return urls, headings, snippets


def verify_link(repo, head, source, url):
    parsed = urlsplit(url)
    repo_prefix = "/Reguluspt/valora-engineering/blob/main/"
    if parsed.netloc:
        require(parsed.scheme in {"http", "https"}, "Unsupported external link scheme")
        if parsed.netloc.lower() != "github.com" or not parsed.path.startswith(
            repo_prefix
        ):
            return False
        path = unquote(parsed.path.removeprefix(repo_prefix))
    elif parsed.scheme:
        require(parsed.scheme == "mailto", "Unsupported Markdown link scheme")
        return False
    else:
        ref = unquote(parsed.path)
        path = (
            posixpath.normpath(posixpath.join(posixpath.dirname(source), ref))
            if ref
            else source
        )
    require(
        path not in (".", "..")
        and not path.startswith(("../", "/"))
        and "\\" not in path,
        "Link target is outside candidate",
    )
    repo.git("cat-file", "-e", f"{head}:{path}")
    anchor = unquote(parsed.fragment)
    if anchor and path.endswith(".md") and not re.fullmatch(r"L\d+(?:-L\d+)?", anchor):
        require(
            anchor in markdown_parts(repo.text(head, path))[1],
            f"Missing anchor in {path}",
        )
    return True


def validate(repo, selection):
    base, head = selection["base"], selection["head"]
    repo.git("diff", "--check", "--no-ext-diff", base, head)
    verified, external, parsed = 0, 0, 0
    for item in selection["paths"]:
        name = item["path"]
        source = repo.text(head, name)
        kind = ALLOWLIST[name]
        require(not SECRETS.search(source), f"Likely secret pattern in {name}")
        schema(kind, name, source)
        if kind == "metadata":
            continue
        before = repo.text(base, name) if item["status"] == "M" else ""
        old_links, _, old_json = markdown_parts(before)
        links, _, snippets = markdown_parts(source)
        for url in sorted(links - old_links):
            if verify_link(repo, head, name, url):
                verified += 1
            else:
                external += 1
        for snippet in sorted(snippets - old_json):
            json.loads(snippet)
            parsed += 1
    return {
        "result": "PASS",
        "changed_local_links_and_anchors": verified,
        "external_links_listed_not_fetched": external,
        "changed_json_examples": parsed,
        "secret_check": "Changed-content high-confidence patterns only",
    }


def observe(repo, base, head):
    began = time.perf_counter()
    try:
        require(
            repo.git("rev-parse", "HEAD").decode().strip() == head,
            "Checkout differs from candidate HEAD",
        )
        result = classification(repo, base, head)
    except (ValueError, subprocess.CalledProcessError) as error:
        return {
            "route": "BLOCKED_IDENTITY",
            "base": base,
            "head": head,
            "reason": str(error).splitlines()[0],
            "enforced": False,
        }
    result["enforced"] = False
    if result["route"] == "LIGHT":
        try:
            result["static_checks"] = validate(repo, result)
        except (ValueError, subprocess.CalledProcessError, yaml.YAMLError) as error:
            result["static_checks"] = {
                "result": "FAIL",
                "reason": str(error).splitlines()[0],
            }
    else:
        result["static_checks"] = {"result": "NOT_APPLICABLE_FULL_ROUTE"}
    result["elapsed_ms"] = round((time.perf_counter() - began) * 1000)
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Observe CI routing and validate static changes"
    )
    parser.add_argument("--git-dir", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()
    result = observe(Repository(args.git_dir), args.base, args.head)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return (
        2
        if result["route"] == "BLOCKED_IDENTITY"
        or result["static_checks"]["result"] == "FAIL"
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
