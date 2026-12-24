# ctxdiet

[English](README.md) | [中文](README.zh-CN.md)

How much of your agent's context is already gone before you type anything?

Every coding agent loads your instruction files, rules, skill descriptions
and MCP config into context at the start of every session. It adds up
quietly: one heavy user measured roughly 43k tokens of fixed overhead per
message (their setup, your mileage will vary). Most people have no idea
what their number is, because the files are scattered across four
different tools' config formats.

ctxdiet is a small, zero-dependency CLI that scans the config surface of
Claude Code, Codex, Cursor and Gemini CLI, estimates the resident token
cost of each file, and tells you the total per agent. It can also act as
a CI gate so your CLAUDE.md doesn't grow back.

## Quick start

```bash
# pipx (once published) / from git
pipx install git+https://github.com/xswya/ctxdiet

# or pip
pip install git+https://github.com/xswya/ctxdiet

# or no install at all — it's a single stdlib-only package
git clone https://github.com/xswya/ctxdiet
cd ctxdiet && python -m ctxdiet /path/to/your/project
```

Then, in any project:

```bash
ctxdiet                 # scan current directory + global config in ~
ctxdiet --no-home       # project files only
ctxdiet --budget 8000   # exit 1 if any agent is over 8k resident tokens
ctxdiet --json          # machine-readable output
ctxdiet --svg report.svg
```

## Example output

Real output against a small demo project:

```
ctxdiet — resident context audit (estimates, not exact counts)

  tokens   % win  file
     898    0.4%  CLAUDE.md  [instructions; Claude Code]
     190    0.1%  ~/.claude/CLAUDE.md  [instructions; Claude Code]
      93    0.0%  .cursor/rules/style.mdc  [rules; Cursor]
      49    0.0%  ~/.codex/AGENTS.md  [instructions; Codex]
      48    0.0%  AGENTS.md  [instructions; Codex, Cursor]
      43    0.0%  .mcp.json  [mcp; Claude Code]
                    3 MCP server(s); config text only, tool schemas not counted (lower bound)
      23    0.0%  .claude/skills/deploy/SKILL.md  [skill; Claude Code]
                    name+description only; body loads on demand
                    body ~630 tokens, loaded on demand (not counted)
      20    0.0%  .claude/skills/release-notes/SKILL.md  [skill; Claude Code]
                    name+description only; body loads on demand
                    body ~630 tokens, loaded on demand (not counted)
      19    0.0%  .claude/skills/db-migrate/SKILL.md  [skill; Claude Code]
                    name+description only; body loads on demand
                    body ~630 tokens, loaded on demand (not counted)
      10    0.0%  ~/.gemini/settings.json  [mcp; Gemini CLI]
                    1 MCP server(s); config text only, tool schemas not counted (lower bound)

Resident total per agent (window 200,000):
  Claude Code  ~  1,193 tokens  (0.6% of window)
  Codex        ~     97 tokens  (0.0% of window)
  Cursor       ~    141 tokens  (0.1% of window)
  Gemini CLI   ~     10 tokens  (0.0% of window)

Duplicated paragraphs:
  ~33 tokens x2 (~33 wasted): Always run the full test suite before committing, and never push directly to the…
    - AGENTS.md
    - CLAUDE.md

Suggestions:
  - 1 paragraph(s) are duplicated across files (~33 wasted tokens). Keep one copy and reference it from the others.
  - MCP numbers above are config text only. Real tool schemas usually cost far more; disable servers you do not use in this project.
```

A shared file like `AGENTS.md` is listed once but charged to every agent
that reads it, because each agent pays for it in its own context.

## What it scans

| Agent | Project files | Global files |
|---|---|---|
| Claude Code | `CLAUDE.md`, `.claude/CLAUDE.md`, `.claude/skills/*/SKILL.md`, `.claude/agents/*.md`, `.mcp.json` | `~/.claude/CLAUDE.md`, `~/.claude/skills/`, `~/.claude/agents/`, `~/.claude.json` |
| Codex | `AGENTS.md` | `~/.codex/AGENTS.md`, `~/.codex/config.toml` (MCP sections) |
| Cursor | `AGENTS.md`, `.cursorrules`, `.cursor/rules/*.mdc` | — |
| Gemini CLI | `GEMINI.md` | `~/.gemini/GEMINI.md`, `~/.gemini/settings.json` |

For skills and subagents only the `name` + `description` frontmatter
counts as resident; the body loads on demand and is reported separately.

It also flags paragraphs that are duplicated verbatim across instruction
files — a common way to pay twice for the same rule.

## How the estimate works

No tokenizer, no network, no dependencies. The heuristic:

- CJK characters: ~0.7 tokens each
- everything else: ~1 token per 4 characters

Expect roughly ±20% versus a real tokenizer. Code full of punctuation
runs higher; plain English prose runs lower. The point is comparing files
against each other and watching the total over time, not exact billing.

## Known limitations

- Estimates, not exact token counts. Different agents use different
  tokenizers anyway.
- MCP cost is a lower bound: only the config text is counted. The real
  cost is the tool schemas, which can't be measured offline without
  starting each server. In practice schemas usually cost far more than
  the config text.
- Cursor rules with `globs:` frontmatter only apply to matching files;
  ctxdiet counts them as always-on.
- Nested instruction files in subdirectories (e.g. `packages/foo/CLAUDE.md`)
  are not scanned yet.

## CI gate

```yaml
- run: pip install git+https://github.com/xswya/ctxdiet
- run: ctxdiet --no-home --budget 8000
```

## Development

```bash
python -m unittest discover -s tests
```

Python 3.10+, standard library only.

## License

MIT
