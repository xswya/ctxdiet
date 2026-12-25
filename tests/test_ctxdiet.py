"""Tests for ctxdiet. Run with: python -m unittest discover -s tests"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from ctxdiet.cli import main
from ctxdiet.estimate import estimate_tokens
from ctxdiet.scan import CLAUDE, CODEX, CURSOR, GEMINI, scan

SHARED_PARAGRAPH = (
    "Always run the full test suite before committing, and never push "
    "directly to the main branch without a review from a second person."
)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class FixtureMixin:
    """A fake project + fake home covering all four agents."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.project = root / "project"
        self.home = root / "home"
        self.project.mkdir()
        self.home.mkdir()

        write(self.project / "CLAUDE.md", f"# Project\n\n{SHARED_PARAGRAPH}\n")
        write(self.project / "AGENTS.md", f"# Agents\n\n{SHARED_PARAGRAPH}\n")
        write(self.project / "GEMINI.md", "Gemini instructions here.\n")
        write(self.project / ".cursorrules", "Use tabs, not spaces.\n")
        write(self.project / ".cursor" / "rules" / "style.mdc", "Prefer small functions.\n")
        write(
            self.project / ".claude" / "skills" / "deploy" / "SKILL.md",
            "---\nname: deploy\ndescription: Deploy the app to production.\n---\n"
            + "Long body that only loads on demand. " * 50,
        )
        write(
            self.project / ".claude" / "agents" / "reviewer.md",
            "---\nname: reviewer\ndescription: Reviews pull requests.\n---\nBody.\n",
        )
        write(
            self.project / ".mcp.json",
            json.dumps({"mcpServers": {"fs": {"command": "mcp-fs"}}}),
        )
        write(self.home / ".claude" / "CLAUDE.md", "Global Claude rules.\n")
        write(
            self.home / ".claude.json",
            json.dumps({"mcpServers": {"a": {}, "b": {}}}),
        )
        write(self.home / ".codex" / "AGENTS.md", "Global Codex rules.\n")
        write(
            self.home / ".codex" / "config.toml",
            'model = "gpt-x"\n\n[mcp_servers.docs]\ncommand = "docs-server"\n',
        )
        write(self.home / ".gemini" / "GEMINI.md", "Global Gemini rules.\n")
        write(
            self.home / ".gemini" / "settings.json",
            json.dumps({"mcpServers": {"search": {"command": "search"}}}),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()


class TestEstimate(unittest.TestCase):
    def test_empty_is_zero(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)

    def test_english_magnitude(self) -> None:
        # ~1 token per 4 chars for English.
        tokens = estimate_tokens("hello world, this is a test")
        self.assertGreaterEqual(tokens, 4)
        self.assertLessEqual(tokens, 12)

    def test_cjk_magnitude(self) -> None:
        # 10 CJK chars at ~0.7 tokens each.
        self.assertEqual(estimate_tokens("你好世界这是一个测试"), 7)

    def test_monotonic(self) -> None:
        self.assertLess(estimate_tokens("short"), estimate_tokens("short " * 100))


class TestScan(FixtureMixin, unittest.TestCase):
    def test_discovers_all_agents(self) -> None:
        result = scan(self.project, self.home)
        totals = result.agent_totals()
        for agent in (CLAUDE, CODEX, CURSOR, GEMINI):
            self.assertGreater(totals[agent], 0, agent)

    def test_agents_md_listed_once_charged_per_agent(self) -> None:
        result = scan(self.project, self.home)
        agents_files = [i for i in result.items if i.path.endswith("AGENTS.md")]
        # Project AGENTS.md + global ~/.codex/AGENTS.md, no duplicates.
        self.assertEqual(len(agents_files), 2)
        project_agents = next(i for i in agents_files if not i.path.startswith("~"))
        self.assertEqual(set(project_agents.agents), {CODEX, CURSOR})

    def test_skill_counts_description_only(self) -> None:
        result = scan(self.project, self.home)
        skill = next(i for i in result.items if i.kind == "skill")
        self.assertLess(skill.tokens, 30)  # name + description only
        self.assertGreater(skill.on_demand_tokens, 200)  # body not resident

    def test_duplicate_paragraph_detected(self) -> None:
        result = scan(self.project, self.home)
        self.assertEqual(len(result.duplicates), 1)
        group = result.duplicates[0]
        self.assertEqual(len(group.paths), 2)
        self.assertGreater(group.wasted_tokens, 0)

    def test_no_home_skips_global(self) -> None:
        result = scan(self.project, None)
        self.assertFalse(any(i.path.startswith("~") for i in result.items))

    def test_broken_json_warns_not_crashes(self) -> None:
        write(self.project / ".mcp.json", "{not json")
        result = scan(self.project, self.home)
        self.assertTrue(any("invalid JSON" in w for w in result.warnings))


class TestCli(FixtureMixin, unittest.TestCase):
    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([str(self.project), "--home", str(self.home), *args])
        return code, out.getvalue(), err.getvalue()

    def test_text_report(self) -> None:
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("Resident total per agent", out)
        self.assertIn("Duplicated paragraphs", out)

    def test_budget_exceeded_exits_1(self) -> None:
        code, out, err = self.run_cli("--budget", "1")
        self.assertEqual(code, 1)
        self.assertIn("OVER BUDGET", out)
        self.assertIn("over", err)

    def test_budget_ok_exits_0(self) -> None:
        code, _, _ = self.run_cli("--budget", "1000000")
        self.assertEqual(code, 0)

    def test_json_structure(self) -> None:
        code, out, _ = self.run_cli("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIn("items", payload)
        self.assertIn("agents", payload)
        self.assertIn("duplicates", payload)
        self.assertEqual(len(payload["duplicates"]), 1)
        for agent in (CLAUDE, CODEX, CURSOR, GEMINI):
            self.assertIn(agent, payload["agents"])

    def test_svg_written(self) -> None:
        svg_path = Path(self._tmp.name) / "report.svg"
        code, _, _ = self.run_cli("--svg", str(svg_path))
        self.assertEqual(code, 0)
        svg = svg_path.read_text(encoding="utf-8")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("ctxdiet", svg)

    def test_missing_directory(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            code = main([str(Path(self._tmp.name) / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err.getvalue())


if __name__ == "__main__":
    unittest.main()


class TestScanV02(FixtureMixin, unittest.TestCase):
    def test_claude_local_and_rules(self) -> None:
        write(self.project / "CLAUDE.local.md", "Local notes. " * 20)
        write(self.project / ".claude" / "rules" / "style.md", "Always rule. " * 20)
        write(
            self.project / ".claude" / "rules" / "api.md",
            "---\npaths:\n  - \"src/api/**\"\n---\n" + "Scoped rule. " * 50,
        )
        result = scan(self.project, self.home)
        by_path = {i.path: i for i in result.items}
        self.assertGreater(by_path["CLAUDE.local.md"].tokens, 0)
        self.assertGreater(by_path[".claude/rules/style.md"].tokens, 0)
        scoped = by_path[".claude/rules/api.md"]
        self.assertEqual(scoped.tokens, 0)  # not resident
        self.assertGreater(scoped.on_demand_tokens, 0)

    def test_imports_followed_and_code_spans_ignored(self) -> None:
        write(self.project / "docs" / "conventions.md", "Imported text. " * 30)
        write(
            self.project / "CLAUDE.md",
            "# P\n\n@docs/conventions.md\n\n`@docs/ignored.md`\n\n"
            "```\n@docs/also-ignored.md\n```\n",
        )
        result = scan(self.project, self.home)
        imports = [i for i in result.items if i.kind == "import"]
        self.assertEqual([i.path for i in imports], ["docs/conventions.md"])
        self.assertGreater(imports[0].tokens, 0)
        self.assertFalse(any("ignored" in w for w in result.warnings))

    def test_import_outside_roots_not_followed(self) -> None:
        outside = Path(self._tmp.name) / "secret.md"
        write(outside, "SECRET PARAGRAPH " * 10)
        write(self.project / "CLAUDE.md", f"# P\n\n@{outside}\n")
        result = scan(self.project, self.home)
        self.assertFalse(any(i.kind == "import" for i in result.items))
        self.assertTrue(any("outside" in w for w in result.warnings))

    def test_agents_override_replaces_for_codex_only(self) -> None:
        write(self.project / "AGENTS.override.md", "Override. " * 20)
        result = scan(self.project, self.home)
        by_path = {i.path: i for i in result.items}
        self.assertEqual(set(by_path["AGENTS.md"].agents), {CURSOR})
        self.assertEqual(set(by_path["AGENTS.override.md"].agents), {CODEX})

    def test_cursor_globs_rule_is_on_demand(self) -> None:
        write(
            self.project / ".cursor" / "rules" / "ts.mdc",
            "---\nglobs: [\"**/*.ts\"]\nalwaysApply: false\n---\n" + "TS rule. " * 50,
        )
        result = scan(self.project, self.home)
        rule = next(i for i in result.items if i.path.endswith("ts.mdc"))
        self.assertEqual(rule.tokens, 0)
        self.assertGreater(rule.on_demand_tokens, 0)

    def test_more_mcp_and_skills_surfaces(self) -> None:
        write(self.project / ".cursor" / "mcp.json",
              json.dumps({"mcpServers": {"a": {"command": "x"}}}))
        write(self.project / ".gemini" / "settings.json",
              json.dumps({"mcpServers": {"b": {"command": "y"}}}))
        write(self.project / ".codex" / "config.toml",
              '[mcp_servers.docs]\ncommand = "docs"\n')
        write(self.project / ".agents" / "skills" / "ship" / "SKILL.md",
              "---\nname: ship\ndescription: Ship it.\n---\nBody.\n")
        result = scan(self.project, self.home)
        mcp_agents = {a for i in result.items if i.kind == "mcp" for a in i.agents}
        self.assertEqual(mcp_agents, {CLAUDE, CODEX, CURSOR, GEMINI})
        skill = next(i for i in result.items if "ship" in i.path)
        self.assertEqual(set(skill.agents), {CODEX, CURSOR})
