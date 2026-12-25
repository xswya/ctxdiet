<div align="center">

# ctxdiet

**你还没打字，agent 的上下文已经被你的配置吃掉多少？**

How much of your agent's context is already gone before you type anything?

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Zero dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen)](pyproject.toml)
[![Stars](https://img.shields.io/github/stars/xswya/ctxdiet?style=social)](https://github.com/xswya/ctxdiet)

[中文](#中文) · [English](#english) · [中文独立版](README.zh-CN.md)

<img src="demo-report.svg" alt="ctxdiet report card" width="640">

</div>

---

## 中文

每个编程 agent 在每次会话开始时，都会把指令文件、规则、技能描述和 MCP 配置加载进上下文。这笔开销涨得很安静：有重度用户实测每条消息固定开销约 43k token（那是他的配置，因人而异）。大多数人不知道自己的数字是多少，因为这些文件散落在四个工具各自的配置格式里。

ctxdiet 是一个零依赖的小 CLI，扫描 **Claude Code、Codex、Cursor、Gemini CLI** 的配置面，估算每个文件的常驻 token 开销，给出每个 agent 的总量。也可以当 CI 门禁，防止 CLAUDE.md 悄悄长回去。

### 快速开始

```bash
# pipx / pip 从 git 安装
pipx install git+https://github.com/xswya/ctxdiet

# 或免安装——纯标准库单包
git clone https://github.com/xswya/ctxdiet
cd ctxdiet && python -m ctxdiet /path/to/your/project
```

在任意项目里：

```bash
ctxdiet                 # 扫当前目录 + ~ 下的全局配置
ctxdiet --no-home       # 只扫项目文件
ctxdiet --budget 8000   # 任一 agent 常驻超 8k token 时退出码 1
ctxdiet --json          # 机器可读输出
ctxdiet --svg report.svg  # 生成可分享的报告卡
```

### 示例输出

对一个小型 demo 项目的真实输出：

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

Resident total per agent (window 200,000):
  Claude Code  ~  1,193 tokens  (0.6% of window)
  Codex        ~     97 tokens  (0.0% of window)
  Cursor       ~    141 tokens  (0.1% of window)
  Gemini CLI   ~     10 tokens  (0.0% of window)

Duplicated paragraphs:
  ~33 tokens x2 (~33 wasted): Always run the full test suite before committing…
    - AGENTS.md
    - CLAUDE.md
```

`AGENTS.md` 这类共享文件只列一次，但会计入每个读它的 agent——因为每个 agent 都在自己的上下文里为它付费。

### 扫什么

| Agent | 项目文件 | 全局文件 |
|---|---|---|
| Claude Code | `CLAUDE.md`、`CLAUDE.local.md`、`.claude/CLAUDE.md`、`.claude/rules/**/*.md`、`.claude/skills/*/SKILL.md`、`.claude/agents/*.md`、`.mcp.json`，及 `@path` 导入（递归 4 层） | `~/.claude/CLAUDE.md`、`~/.claude/rules/`、`~/.claude/skills/`、`~/.claude/agents/`、`~/.claude.json` |
| Codex | `AGENTS.md`（`AGENTS.override.md` 存在时以它为准）、`.agents/skills/`、`.codex/config.toml`（MCP 段） | `~/.codex/AGENTS.md`（或 override）、`~/.codex/config.toml`、`~/.agents/skills/`、`~/.codex/skills/` |
| Cursor | `AGENTS.md`、`.cursorrules`、`.cursor/rules/**/*.mdc`、`.agents/skills/`、`.cursor/skills/`、`.cursor/mcp.json` | `~/.cursor/skills/`、`~/.cursor/mcp.json` |
| Gemini CLI | `GEMINI.md`（含 `@path` 导入）、`.gemini/settings.json`（MCP） | `~/.gemini/GEMINI.md`、`~/.gemini/settings.json` |

技能和子 agent 只统计 `name` + `description` 为常驻开销，正文按需加载、单独标注。另外会检测指令文件之间逐字重复的段落——同一条规则付两次钱，是很常见的浪费。

### 估算方法

无分词器、无网络、无依赖。启发式规则：CJK 字符约 0.7 token/字，其余字符约 1 token/4 字符。与真实分词器相比误差约 ±20%。这个工具的意义是文件之间互相比较、盯住总量变化，不是精确计费。

### 已知限制

- 是估算不是精确计数，各 agent 的分词器也不同。
- MCP 开销是下限：只统计配置文本。真正的开销是工具 schema，不启动 server 无法离线测量，实际通常大得多。
- 带 `globs:` 的 Cursor 规则和带 `paths:` 的 Claude 规则只对匹配文件生效，ctxdiet 按按需加载统计、不计入常驻总量。
- `@path` 导入只跟随解析后仍在项目或 home 目录内的文件；指向外面的导入会报警告且不计数（避免扫陌生仓库时读到项目外文件）。
- 子目录里的嵌套指令文件暂未扫描。

### CI 门禁

```yaml
- run: pip install git+https://github.com/xswya/ctxdiet
- run: ctxdiet --no-home --budget 8000
```

---

## English

Every coding agent loads your instruction files, rules, skill descriptions and MCP config into context at the start of every session. It adds up quietly: one heavy user measured roughly 43k tokens of fixed overhead per message (their setup, your mileage will vary). Most people have no idea what their number is, because the files are scattered across four different tools' config formats.

ctxdiet is a small, zero-dependency CLI that scans the config surface of **Claude Code, Codex, Cursor and Gemini CLI**, estimates the resident token cost of each file, and tells you the total per agent. It can also act as a CI gate so your CLAUDE.md doesn't grow back.

### Quick start

```bash
pipx install git+https://github.com/xswya/ctxdiet

# or no install at all — stdlib only
git clone https://github.com/xswya/ctxdiet
cd ctxdiet && python -m ctxdiet /path/to/your/project
```

```bash
ctxdiet                 # scan current directory + global config in ~
ctxdiet --no-home       # project files only
ctxdiet --budget 8000   # exit 1 if any agent is over 8k resident tokens
ctxdiet --json          # machine-readable output
ctxdiet --svg report.svg
```

Shared files like `AGENTS.md` are listed once but charged to every agent that reads them — each agent pays for it in its own context. Skills and sub-agents count only their `name` + `description` as resident; bodies load on demand and are noted separately. Verbatim duplicated paragraphs across instruction files are flagged too.

### How the estimate works

No tokenizer, no network, no dependencies. CJK characters ≈ 0.7 token each, everything else ≈ 1 token per 4 characters. Expect roughly ±20% versus a real tokenizer. The point is comparing files against each other and watching the total, not exact billing.

### Limitations

- Estimates, not exact counts; each agent tokenizes differently anyway.
- MCP numbers are a lower bound: config text only. Real tool schemas usually cost far more and can't be measured offline without starting the server.
- Cursor rules with `globs:` and Claude rules with `paths:` only apply to matching files; ctxdiet reports them as on-demand, not resident.
- `@path` imports are followed only when they resolve inside the scanned project or home; imports pointing outside are warned about and not counted, so scanning an unfamiliar repo never reads files outside it.
- Nested instruction files in subdirectories are not scanned yet.

### CI gate

```yaml
- run: pip install git+https://github.com/xswya/ctxdiet
- run: ctxdiet --no-home --budget 8000
```

---

## 开发 / Development

```bash
python -m unittest discover -s tests
```

Python 3.10+，仅标准库。/ Python 3.10+, standard library only.

## License

[MIT](LICENSE)
