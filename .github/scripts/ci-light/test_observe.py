import subprocess
import tempfile
import unittest
from pathlib import Path

from observe import ALLOWLIST, Repository, observe


class RoutingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "-q", "--initial-branch=main")
        self.git("config", "user.name", "Routing fixture")
        self.git("config", "user.email", "routing-fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.write("docs/index.md", "# Documentation\n")
        self.base = self.commit("Initial fixture")
        self.repo = Repository(self.root)
        self.assertEqual(self.repo.commit(self.base), self.base)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.root), *args], text=True
        ).strip()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")

    def commit(self, message):
        for path in self.root.rglob("*"):
            if path.is_file() and ".git" not in path.relative_to(self.root).parts:
                self.git("add", "--", str(path))
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def route(self, head=None, base=None):
        return observe(
            self.repo, base or self.base, head or self.git("rev-parse", "HEAD")
        )

    def test_light_validates_new_internal_link(self):
        self.write("docs/index.md", "# Documentation\n\n[Contents](#documentation)\n")
        self.commit("Documentation link")
        result = self.route()
        self.assertEqual(result["route"], "LIGHT")
        self.assertEqual(result["static_checks"]["changed_local_links_and_anchors"], 1)

    def test_force_full_overrides_an_eligible_diff(self):
        self.write("docs/index.md", "# Updated navigation\n")
        candidate = self.commit("Documentation update")
        result = observe(self.repo, self.base, candidate, force_full=True)
        self.assertEqual(result["route"], "FULL")
        self.assertEqual(result["static_checks"]["result"], "NOT_APPLICABLE_FULL_ROUTE")

    def test_skill_frontmatter_and_metadata(self):
        self.write(
            ".agents/skills/valora-session-handoff/SKILL.md",
            "---\nname: valora-session-handoff\ndescription: Resume a Valora session\n---\n",
        )
        self.write(
            ".agents/skills/valora-session-handoff/agents/openai.yaml",
            'interface:\n  display_name: "Valora handoff"\n  short_description: "Resume a session"\n',
        )
        self.commit("Static skill")
        result = self.route()
        self.assertEqual(result["route"], "LIGHT")
        self.assertEqual(result["static_checks"]["result"], "PASS")
        self.assertEqual(len(ALLOWLIST), 4)

    def test_bad_link_and_duplicate_metadata_fail(self):
        self.write("docs/index.md", "# Documentation\n\n[Contents](#absent)\n")
        self.commit("Add invalid anchor")
        self.assertEqual(self.route()["static_checks"]["result"], "FAIL")
        self.write("docs/index.md", "# Documentation\n")
        self.write(
            ".agents/skills/valora-session-handoff/agents/openai.yaml",
            "interface:\n  display_name: First\n  display_name: Duplicate\n  short_description: Example\n",
        )
        self.commit("Add duplicate metadata")
        self.assertEqual(self.route()["static_checks"]["result"], "FAIL")

    def test_mixed_changes_require_full_ci(self):
        self.write("docs/index.md", "# Documentation\n\nNavigation\n")
        self.write(
            ".agents/skills/valora-session-handoff/scripts/checkpoint.py", "# Example\n"
        )
        self.commit("Docs and executable helper")
        result = self.route()
        self.assertEqual(result["route"], "FULL")
        self.assertEqual(result["static_checks"]["result"], "NOT_APPLICABLE_FULL_ROUTE")
        self.assertEqual(len(result["full_route_reasons"]), 1)

    def test_unknown_markdown_path_requires_full_ci(self):
        self.write("CODEX.md", "# Governance\n")
        self.commit("Governance Markdown")
        self.assertEqual(self.route()["route"], "FULL")

    def test_rename_from_allowlist_requires_full_ci(self):
        self.git("mv", "docs/index.md", "docs/renamed.md")
        self.commit("Rename navigation")
        result = self.route()
        self.assertEqual(result["route"], "FULL")
        self.assertEqual({path["status"] for path in result["paths"]}, {"A", "D"})

    def test_mode_change_requires_full_ci(self):
        self.git("update-index", "--chmod=+x", "docs/index.md")
        self.git("commit", "-qm", "Make documentation executable")
        self.assertEqual(self.route()["route"], "FULL")

    def test_stale_candidate_base_requires_full_ci(self):
        self.git("switch", "-qc", "candidate")
        self.write("docs/index.md", "# Updated documentation\n")
        candidate = self.commit("Update navigation")
        self.git("switch", "-q", "main")
        self.write("backend/example.py", "# Change on base\n")
        newer_base = self.commit("Advance base")
        self.git("switch", "-q", "candidate")
        result = self.route(head=candidate, base=newer_base)
        self.assertEqual(result["route"], "FULL")
        self.assertEqual(result["merge_base"], self.base)

    def test_invalid_identity_blocks_the_route(self):
        self.assertEqual(self.route(base="0" * 40)["route"], "BLOCKED_IDENTITY")
        self.assertEqual(self.route(head="0" * 40)["route"], "BLOCKED_IDENTITY")
        self.assertEqual(self.route()["route"], "BLOCKED_IDENTITY")


if __name__ == "__main__":
    unittest.main()
