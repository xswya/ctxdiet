"""Text, JSON and SVG rendering of a scan result."""

from __future__ import annotations

import json
from xml.sax.saxutils import escape as xml_escape

from .scan import ALL_AGENTS, ScanResult


def _pct(tokens: int, window: int) -> float:
    return (100.0 * tokens / window) if window else 0.0


def suggestions(result: ScanResult, window: int) -> list[str]:
    """A few concrete, data-driven slimming hints."""
    tips: list[str] = []
    if result.items:
        biggest = result.items[0]
        if biggest.tokens >= 1000:
            tips.append(
                f"{biggest.path} alone is ~{biggest.tokens:,} tokens "
                f"({_pct(biggest.tokens, window):.1f}% of the window). "
                "Move rarely-needed sections into a skill or a doc the "
                "agent reads on demand."
            )
    if result.duplicates:
        wasted = sum(group.wasted_tokens for group in result.duplicates)
        tips.append(
            f"{len(result.duplicates)} paragraph(s) are duplicated across "
            f"files (~{wasted:,} wasted tokens). Keep one copy and "
            "reference it from the others."
        )
    skills = [item for item in result.items if item.kind in ("skill", "subagent")]
    if len(skills) >= 5:
        total = sum(item.tokens for item in skills)
        tips.append(
            f"{len(skills)} skills/subagents add ~{total:,} resident tokens "
            "in descriptions alone. Shorten descriptions or drop the ones "
            "you never invoke."
        )
    mcp = [item for item in result.items if item.kind == "mcp"]
    if mcp:
        tips.append(
            "MCP numbers above are config text only. Real tool schemas "
            "usually cost far more; disable servers you do not use in "
            "this project."
        )
    return tips[:3]


def render_text(result: ScanResult, window: int, budget: int | None = None) -> str:
    lines: list[str] = []
    lines.append("ctxdiet — resident context audit (estimates, not exact counts)")
    lines.append("")

    if not result.items:
        lines.append("No agent config files found.")
    else:
        lines.append(f"{'tokens':>8}  {'% win':>6}  file")
        for item in result.items:
            lines.append(
                f"{item.tokens:>8,}  {_pct(item.tokens, window):>5.1f}%  "
                f"{item.path}  [{item.kind}; {', '.join(item.agents)}]"
            )
            if item.note:
                lines.append(f"{'':>8}  {'':>6}    {item.note}")
            if item.on_demand_tokens:
                lines.append(
                    f"{'':>8}  {'':>6}    body ~{item.on_demand_tokens:,} tokens, "
                    "loaded on demand (not counted)"
                )

    lines.append("")
    lines.append(f"Resident total per agent (window {window:,}):")
    totals = result.agent_totals()
    for agent in ALL_AGENTS:
        total = totals[agent]
        line = f"  {agent:<12} ~{total:>7,} tokens  ({_pct(total, window):.1f}% of window)"
        if budget is not None and total > budget:
            line += f"  OVER BUDGET by {total - budget:,}"
        lines.append(line)

    if result.duplicates:
        lines.append("")
        lines.append("Duplicated paragraphs:")
        for group in result.duplicates:
            lines.append(
                f"  ~{group.tokens_each:,} tokens x{len(group.paths)} "
                f"(~{group.wasted_tokens:,} wasted): {group.preview}"
            )
            for path in group.paths:
                lines.append(f"    - {path}")

    tips = suggestions(result, window)
    if tips:
        lines.append("")
        lines.append("Suggestions:")
        for tip in tips:
            lines.append(f"  - {tip}")

    if result.warnings:
        lines.append("")
        lines.append("Warnings:")
        for warning in result.warnings:
            lines.append(f"  - {warning}")

    return "\n".join(lines) + "\n"


def render_json(result: ScanResult, window: int, budget: int | None = None) -> str:
    totals = result.agent_totals()
    payload = {
        "window": window,
        "budget": budget,
        "items": [
            {
                "path": item.path,
                "kind": item.kind,
                "agents": list(item.agents),
                "tokens": item.tokens,
                "percent_of_window": round(_pct(item.tokens, window), 2),
                "on_demand_tokens": item.on_demand_tokens,
                "note": item.note,
            }
            for item in result.items
        ],
        "agents": {
            agent: {
                "tokens": totals[agent],
                "percent_of_window": round(_pct(totals[agent], window), 2),
                "over_budget_by": (
                    max(0, totals[agent] - budget) if budget is not None else None
                ),
            }
            for agent in ALL_AGENTS
        },
        "duplicates": [
            {
                "preview": group.preview,
                "paths": group.paths,
                "tokens_each": group.tokens_each,
                "wasted_tokens": group.wasted_tokens,
            }
            for group in result.duplicates
        ],
        "warnings": result.warnings,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def render_svg(result: ScanResult, window: int) -> str:
    """A small shareable report card. Pure string building, no deps."""
    totals = result.agent_totals()
    worst_agent = max(ALL_AGENTS, key=lambda agent: totals[agent])
    worst = totals[worst_agent]
    top = result.items[:5]

    width = 640
    row_height = 26
    height = 150 + row_height * max(len(top), 1) + 30
    bar_max = width - 260

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#0d1117"/>',
        '<text x="24" y="38" font-family="monospace" font-size="20" '
        'fill="#e6edf3">ctxdiet — resident context audit</text>',
        f'<text x="24" y="66" font-family="monospace" font-size="14" '
        f'fill="#8b949e">{xml_escape(worst_agent)}: ~{worst:,} tokens '
        f'before you type ({_pct(worst, window):.1f}% of {window:,} window)</text>',
    ]

    y = 100
    max_tokens = max((item.tokens for item in top), default=1) or 1
    for item in top:
        bar = max(2, int(bar_max * item.tokens / max_tokens))
        label = item.path
        if len(label) > 44:
            label = "…" + label[-43:]
        parts.append(
            f'<text x="24" y="{y + 13}" font-family="monospace" '
            f'font-size="12" fill="#e6edf3">{xml_escape(label)}</text>'
        )
        parts.append(
            f'<rect x="24" y="{y + 17}" width="{bar}" height="6" fill="#f0883e"/>'
        )
        parts.append(
            f'<text x="{width - 24}" y="{y + 13}" text-anchor="end" '
            f'font-family="monospace" font-size="12" fill="#8b949e">'
            f'~{item.tokens:,}</text>'
        )
        y += row_height

    parts.append(
        f'<text x="24" y="{height - 14}" font-family="monospace" '
        'font-size="11" fill="#8b949e">estimates only — github.com/xswya/ctxdiet</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"
