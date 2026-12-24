"""Discovery of agent configuration files and their resident cost.

"Resident" means the text an agent loads into context on every session
before the user types anything: instruction files, rule files, and the
name+description frontmatter of skills/subagents (their bodies load on
demand, so they are reported separately and not counted as resident).

MCP servers also cost context (tool schemas), but the real schema size
cannot be known offline without starting the server. We count the config
text itself and label it as an estimate / lower bound.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .estimate import estimate_tokens

CLAUDE = "Claude Code"
CODEX = "Codex"
CURSOR = "Cursor"
GEMINI = "Gemini CLI"
ALL_AGENTS = (CLAUDE, CODEX, CURSOR, GEMINI)


@dataclass
class Item:
    """One configuration source found on disk."""

    path: str  # display path (~/... for home files)
    kind: str  # instructions | rules | skill | subagent | mcp
    agents: tuple[str, ...]
    tokens: int  # resident estimate
    note: str = ""
    on_demand_tokens: int = 0  # body loaded only when invoked (skills)


@dataclass
class DuplicateGroup:
    """A paragraph that appears verbatim in more than one file."""

    preview: str
    paths: list[str]
    tokens_each: int

    @property
    def wasted_tokens(self) -> int:
        return self.tokens_each * (len(self.paths) - 1)


@dataclass
class ScanResult:
    items: list[Item] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    duplicates: list[DuplicateGroup] = field(default_factory=list)

    def agent_totals(self) -> dict[str, int]:
        """Resident tokens per agent. A shared file counts once per agent
        that reads it, because each agent pays for it in its own context."""
        totals = {agent: 0 for agent in ALL_AGENTS}
        for item in self.items:
            for agent in item.agents:
                totals[agent] += item.tokens
        return totals


def _read(path: Path, warnings: list[str]) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        warnings.append(f"could not read {path}: {exc.strerror or exc}")
        return None


def _display(path: Path, home: Path | None, project: Path | None = None) -> str:
    if home is not None:
        try:
            return "~/" + str(path.relative_to(home))
        except ValueError:
            pass
    if project is not None:
        try:
            return str(path.relative_to(project))
        except ValueError:
            pass
    return str(path)


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Split YAML-ish frontmatter from the body.

    Only flat ``key: value`` pairs are understood, which is all skill and
    subagent files use for name/description. Returns ({}, text) when
    there is no frontmatter block.
    """
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    block = text[3:end]
    body = text[end + 4 :].lstrip("\n")
    fields: dict[str, str] = {}
    current_key: str | None = None
    for line in block.splitlines():
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if match:
            current_key = match.group(1)
            fields[current_key] = match.group(2).strip().strip("\"'")
        elif current_key and line.startswith((" ", "\t")):
            # Continuation line of a folded value.
            fields[current_key] = (fields[current_key] + " " + line.strip()).strip()
    return fields, body


class _Scanner:
    def __init__(self, project: Path, home: Path | None) -> None:
        self.project = project
        self.home = home
        self.result = ScanResult()
        self._seen_paths: set[Path] = set()
        self._texts: dict[str, str] = {}  # display path -> full text (for dup check)

    # -- helpers -----------------------------------------------------

    def _claim(self, path: Path) -> bool:
        """True the first time a real path is seen (dedupe symlinks etc.)."""
        try:
            key = path.resolve()
        except OSError:
            key = path
        if key in self._seen_paths:
            return False
        self._seen_paths.add(key)
        return True

    def add_file(
        self,
        path: Path,
        kind: str,
        agents: tuple[str, ...],
        note: str = "",
    ) -> None:
        if not path.is_file() or not self._claim(path):
            return
        text = _read(path, self.result.warnings)
        if text is None:
            return
        display = _display(path, self.home, self.project)
        self._texts[display] = text
        self.result.items.append(
            Item(display, kind, agents, estimate_tokens(text), note)
        )

    def add_frontmatter_file(
        self, path: Path, kind: str, agents: tuple[str, ...]
    ) -> None:
        """Skills/subagents: only name+description are resident."""
        if not path.is_file() or not self._claim(path):
            return
        text = _read(path, self.result.warnings)
        if text is None:
            return
        fields, body = parse_frontmatter(text)
        resident_text = " ".join(
            part for part in (fields.get("name", ""), fields.get("description", "")) if part
        )
        display = _display(path, self.home, self.project)
        note = "name+description only; body loads on demand"
        if not resident_text:
            note = "no name/description frontmatter found"
            self.result.warnings.append(
                f"{display}: no name/description frontmatter; counted as 0 resident"
            )
        self.result.items.append(
            Item(
                display,
                kind,
                agents,
                estimate_tokens(resident_text),
                note,
                on_demand_tokens=estimate_tokens(body),
            )
        )

    def add_mcp_json(
        self, path: Path, agents: tuple[str, ...], key: str = "mcpServers"
    ) -> None:
        if not path.is_file() or not self._claim(path):
            return
        text = _read(path, self.result.warnings)
        if text is None:
            return
        display = _display(path, self.home, self.project)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            self.result.warnings.append(f"{display}: invalid JSON ({exc.msg}); skipped")
            return
        servers = data.get(key) if isinstance(data, dict) else None
        if not isinstance(servers, dict) or not servers:
            return
        config_text = json.dumps(servers, ensure_ascii=False)
        self.result.items.append(
            Item(
                display,
                "mcp",
                agents,
                estimate_tokens(config_text),
                f"{len(servers)} MCP server(s); config text only, "
                "tool schemas not counted (lower bound)",
            )
        )

    def add_codex_mcp_toml(self, path: Path) -> None:
        if not path.is_file() or not self._claim(path):
            return
        text = _read(path, self.result.warnings)
        if text is None:
            return
        # Rough scan: collect [mcp_servers.<name>] sections until the
        # next top-level table header.
        section_lines: list[str] = []
        servers: set[str] = set()
        in_mcp = False
        for line in text.splitlines():
            header = re.match(r"^\s*\[mcp_servers\.([^\].]+)", line)
            if header:
                in_mcp = True
                servers.add(header.group(1).strip("\"'"))
                section_lines.append(line)
                continue
            if re.match(r"^\s*\[", line):
                in_mcp = False
            if in_mcp:
                section_lines.append(line)
        if not servers:
            return
        self.result.items.append(
            Item(
                _display(path, self.home, self.project),
                "mcp",
                (CODEX,),
                estimate_tokens("\n".join(section_lines)),
                f"{len(servers)} MCP server(s); config text only, "
                "tool schemas not counted (lower bound)",
            )
        )

    # -- main scan ---------------------------------------------------

    def run(self) -> ScanResult:
        p, home = self.project, self.home

        # Instruction files. AGENTS.md is read by several agents; it is
        # listed once and charged to each agent that reads it.
        self.add_file(p / "CLAUDE.md", "instructions", (CLAUDE,))
        self.add_file(p / ".claude" / "CLAUDE.md", "instructions", (CLAUDE,))
        self.add_file(p / "AGENTS.md", "instructions", (CODEX, CURSOR))
        self.add_file(p / "GEMINI.md", "instructions", (GEMINI,))
        self.add_file(p / ".cursorrules", "rules", (CURSOR,))
        rules_dir = p / ".cursor" / "rules"
        if rules_dir.is_dir():
            for rule in sorted(rules_dir.glob("*.mdc")):
                self.add_file(rule, "rules", (CURSOR,))

        # Project skills / subagents (Claude Code layout).
        self._scan_skills(p / ".claude" / "skills")
        self._scan_subagents(p / ".claude" / "agents")

        # Project MCP config.
        self.add_mcp_json(p / ".mcp.json", (CLAUDE,))

        if home is not None:
            self.add_file(home / ".claude" / "CLAUDE.md", "instructions", (CLAUDE,))
            self._scan_skills(home / ".claude" / "skills")
            self._scan_subagents(home / ".claude" / "agents")
            self.add_mcp_json(home / ".claude.json", (CLAUDE,))
            self.add_file(home / ".codex" / "AGENTS.md", "instructions", (CODEX,))
            self.add_codex_mcp_toml(home / ".codex" / "config.toml")
            self.add_file(home / ".gemini" / "GEMINI.md", "instructions", (GEMINI,))
            self.add_mcp_json(home / ".gemini" / "settings.json", (GEMINI,))

        self.result.items.sort(key=lambda item: item.tokens, reverse=True)
        self.result.duplicates = self._find_duplicates()
        return self.result

    def _scan_skills(self, skills_dir: Path) -> None:
        if not skills_dir.is_dir():
            return
        for skill in sorted(skills_dir.glob("*/SKILL.md")):
            self.add_frontmatter_file(skill, "skill", (CLAUDE,))

    def _scan_subagents(self, agents_dir: Path) -> None:
        if not agents_dir.is_dir():
            return
        for agent_file in sorted(agents_dir.glob("*.md")):
            self.add_frontmatter_file(agent_file, "subagent", (CLAUDE,))

    def _find_duplicates(self) -> list[DuplicateGroup]:
        """Identical non-empty paragraphs shared by 2+ instruction files."""
        paragraph_paths: dict[str, list[str]] = {}
        for display, text in self._texts.items():
            seen_here: set[str] = set()
            for raw in re.split(r"\n\s*\n", text):
                normalized = " ".join(raw.split())
                # Skip headings and one-liners; they repeat innocently.
                if len(normalized) < 40 or normalized.startswith("#"):
                    continue
                if normalized in seen_here:
                    continue
                seen_here.add(normalized)
                paragraph_paths.setdefault(normalized, []).append(display)
        groups = [
            DuplicateGroup(
                preview=paragraph[:80] + ("…" if len(paragraph) > 80 else ""),
                paths=sorted(paths),
                tokens_each=estimate_tokens(paragraph),
            )
            for paragraph, paths in paragraph_paths.items()
            if len(paths) > 1
        ]
        groups.sort(key=lambda group: group.wasted_tokens, reverse=True)
        return groups


def scan(project: Path, home: Path | None) -> ScanResult:
    """Scan *project* plus global config under *home* (None skips home)."""
    return _Scanner(project, home).run()
