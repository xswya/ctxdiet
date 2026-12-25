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


_IMPORT_RE = re.compile(r"(?<![\w`])@((?:~/|/|\./|\.\./)?[\w./~-]+\.[A-Za-z0-9]+)")


def _extract_imports(text: str) -> list[str]:
    """@path imports, skipping fenced code blocks and inline code spans
    (both stay literal in Claude Code / Gemini CLI)."""
    kept: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if not in_fence:
            kept.append(re.sub(r"`[^`]*`", "", line))
    seen: list[str] = []
    for match in _IMPORT_RE.finditer("\n".join(kept)):
        target = match.group(1).rstrip(".")
        if target not in seen:
            seen.append(target)
    return seen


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
    ) -> str | None:
        if not path.is_file() or not self._claim(path):
            return None
        text = _read(path, self.result.warnings)
        if text is None:
            return None
        display = _display(path, self.home, self.project)
        self._texts[display] = text
        self.result.items.append(
            Item(display, kind, agents, estimate_tokens(text), note)
        )
        return text

    def add_instruction_file(
        self, path: Path, agents: tuple[str, ...], follow_imports: bool = False
    ) -> None:
        """Instruction file; Claude/Gemini @imports expand at launch, so
        imported files are resident too and counted as their own items."""
        text = self.add_file(path, "instructions", agents)
        if text is not None and follow_imports:
            self._follow_imports(path, text, agents, depth=1)

    def _follow_imports(
        self, source: Path, text: str, agents: tuple[str, ...], depth: int
    ) -> None:
        if depth > 4:  # Claude Code caps import nesting at four hops
            return
        for target in _extract_imports(text):
            if target.startswith("~/"):
                if self.home is None:
                    continue
                candidate = self.home / target[2:]
            elif target.startswith("/"):
                candidate = Path(target)
            else:
                candidate = source.parent / target
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            # Never read outside the scanned roots: a cloned repo's
            # CLAUDE.md could otherwise point at ~/.ssh or /etc and the
            # duplicate-paragraph preview would echo its contents back.
            roots = [self.project.resolve()]
            if self.home is not None:
                roots.append(self.home.resolve())
            if not any(resolved == r or r in resolved.parents for r in roots):
                self.result.warnings.append(
                    f"{_display(source, self.home, self.project)}: import "
                    f"{target} resolves outside the scanned project/home; "
                    "not followed (its real cost is not counted)"
                )
                continue
            if not resolved.is_file():
                self.result.warnings.append(
                    f"{_display(source, self.home, self.project)}: import "
                    f"{target} not found"
                )
                continue
            imported = self.add_file(
                resolved,
                "import",
                agents,
                note=f"imported by {_display(source, self.home, self.project)}",
            )
            if imported is not None:
                self._follow_imports(resolved, imported, agents, depth + 1)

    def add_rule_file(self, path: Path, agents: tuple[str, ...]) -> None:
        """Claude .claude/rules/*.md and Cursor .cursor/rules/*.mdc.

        Unconditional rules are resident. Path-scoped rules (Claude
        ``paths:`` / Cursor ``globs:``) load only for matching files, so
        they are reported as on-demand, not resident. A Cursor rule with
        only a description is agent-requested: the description is
        resident, the body is not.
        """
        if not path.is_file() or not self._claim(path):
            return
        text = _read(path, self.result.warnings)
        if text is None:
            return
        display = _display(path, self.home, self.project)
        fields, body = parse_frontmatter(text)
        scoped = bool(fields.get("paths") or fields.get("globs"))
        always = fields.get("alwaysApply", "").lower() == "true"
        if scoped and not always:
            self.result.items.append(
                Item(
                    display, "rules", agents, 0,
                    note="path-scoped; loads only for matching files",
                    on_demand_tokens=estimate_tokens(body),
                )
            )
        elif (
            path.suffix == ".mdc"
            and fields.get("description")
            and not always
            and fields.get("alwaysApply", "").lower() == "false"
        ):
            self.result.items.append(
                Item(
                    display, "rules", agents,
                    estimate_tokens(fields["description"]),
                    note="agent-requested; description only is resident",
                    on_demand_tokens=estimate_tokens(body),
                )
            )
        else:
            self._texts[display] = text
            self.result.items.append(
                Item(display, "rules", agents, estimate_tokens(text))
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

        # Claude Code: CLAUDE.md + CLAUDE.local.md, @imports expanded.
        self.add_instruction_file(p / "CLAUDE.md", (CLAUDE,), follow_imports=True)
        self.add_instruction_file(
            p / ".claude" / "CLAUDE.md", (CLAUDE,), follow_imports=True
        )
        self.add_instruction_file(
            p / "CLAUDE.local.md", (CLAUDE,), follow_imports=True
        )
        self._scan_rules(p / ".claude" / "rules", "*.md", (CLAUDE,))

        # AGENTS.md is shared; AGENTS.override.md replaces it for Codex
        # only (Cursor still reads AGENTS.md), so charge accordingly.
        override = p / "AGENTS.override.md"
        if override.is_file() and override.stat().st_size > 0:
            self.add_file(p / "AGENTS.md", "instructions", (CURSOR,))
            self.add_file(
                override, "instructions", (CODEX,),
                note="replaces AGENTS.md for Codex",
            )
        else:
            self.add_file(p / "AGENTS.md", "instructions", (CODEX, CURSOR))

        self.add_instruction_file(p / "GEMINI.md", (GEMINI,), follow_imports=True)
        self.add_file(p / ".cursorrules", "rules", (CURSOR,))
        self._scan_rules(p / ".cursor" / "rules", "*.mdc", (CURSOR,))

        # Skills: Claude layout, the cross-agent .agents layout
        # (Codex + Cursor), and Cursor's own layout.
        self._scan_skills(p / ".claude" / "skills", (CLAUDE,))
        self._scan_subagents(p / ".claude" / "agents")
        self._scan_skills(p / ".agents" / "skills", (CODEX, CURSOR))
        self._scan_skills(p / ".cursor" / "skills", (CURSOR,))

        # Project MCP config, one file per agent.
        self.add_mcp_json(p / ".mcp.json", (CLAUDE,))
        self.add_mcp_json(p / ".cursor" / "mcp.json", (CURSOR,))
        self.add_mcp_json(p / ".gemini" / "settings.json", (GEMINI,))
        self.add_codex_mcp_toml(p / ".codex" / "config.toml")

        if home is not None:
            self.add_instruction_file(
                home / ".claude" / "CLAUDE.md", (CLAUDE,), follow_imports=True
            )
            self._scan_rules(home / ".claude" / "rules", "*.md", (CLAUDE,))
            self._scan_skills(home / ".claude" / "skills", (CLAUDE,))
            self._scan_subagents(home / ".claude" / "agents")
            self.add_mcp_json(home / ".claude.json", (CLAUDE,))

            codex_override = home / ".codex" / "AGENTS.override.md"
            if codex_override.is_file() and codex_override.stat().st_size > 0:
                self.add_file(
                    codex_override, "instructions", (CODEX,),
                    note="replaces ~/.codex/AGENTS.md for Codex",
                )
            else:
                self.add_file(home / ".codex" / "AGENTS.md", "instructions", (CODEX,))
            self.add_codex_mcp_toml(home / ".codex" / "config.toml")
            self._scan_skills(home / ".agents" / "skills", (CODEX, CURSOR))
            self._scan_skills(home / ".codex" / "skills", (CODEX,))
            self._scan_skills(home / ".cursor" / "skills", (CURSOR,))
            self.add_mcp_json(home / ".cursor" / "mcp.json", (CURSOR,))

            self.add_instruction_file(
                home / ".gemini" / "GEMINI.md", (GEMINI,), follow_imports=True
            )
            self.add_mcp_json(home / ".gemini" / "settings.json", (GEMINI,))

        self.result.items.sort(key=lambda item: item.tokens, reverse=True)
        self.result.duplicates = self._find_duplicates()
        return self.result

    def _scan_rules(
        self, rules_dir: Path, pattern: str, agents: tuple[str, ...]
    ) -> None:
        if not rules_dir.is_dir():
            return
        for rule in sorted(rules_dir.rglob(pattern)):
            self.add_rule_file(rule, agents)

    def _scan_skills(
        self, skills_dir: Path, agents: tuple[str, ...] = (CLAUDE,)
    ) -> None:
        if not skills_dir.is_dir():
            return
        for skill in sorted(skills_dir.glob("*/SKILL.md")):
            self.add_frontmatter_file(skill, "skill", agents)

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
