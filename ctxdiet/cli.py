"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .report import render_json, render_svg, render_text
from .scan import scan


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctxdiet",
        description=(
            "Audit how much context your coding-agent config eats before "
            "you type anything (Claude Code, Codex, Cursor, Gemini CLI)."
        ),
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        help="project directory to scan (default: current directory)",
    )
    parser.add_argument(
        "--window",
        type=int,
        default=200_000,
        help="context window size for percentages (default: 200000)",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=None,
        metavar="N",
        help="exit 1 if any agent's resident total exceeds N tokens (CI gate)",
    )
    parser.add_argument(
        "--json", action="store_true", help="machine-readable JSON output"
    )
    parser.add_argument(
        "--svg",
        metavar="PATH",
        default=None,
        help="also write a shareable SVG report card to PATH",
    )
    parser.add_argument(
        "--no-home",
        action="store_true",
        help="skip global config under your home directory",
    )
    parser.add_argument(
        "--home",
        metavar="PATH",
        default=None,
        help="home directory to scan for global config (default: ~)",
    )
    parser.add_argument("--version", action="version", version=f"ctxdiet {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    project = Path(args.path)
    if not project.is_dir():
        print(f"ctxdiet: not a directory: {args.path}", file=sys.stderr)
        return 2
    if args.window <= 0:
        print("ctxdiet: --window must be positive", file=sys.stderr)
        return 2

    if args.no_home:
        home: Path | None = None
    elif args.home:
        home = Path(args.home)
        if not home.is_dir():
            print(f"ctxdiet: --home is not a directory: {args.home}", file=sys.stderr)
            return 2
    else:
        home = Path.home()

    result = scan(project, home)

    if args.svg:
        try:
            Path(args.svg).write_text(render_svg(result, args.window), encoding="utf-8")
        except OSError as exc:
            print(f"ctxdiet: could not write SVG: {exc}", file=sys.stderr)
            return 2

    if args.json:
        sys.stdout.write(render_json(result, args.window, args.budget))
    else:
        sys.stdout.write(render_text(result, args.window, args.budget))

    if args.budget is not None:
        totals = result.agent_totals()
        over = {a: t - args.budget for a, t in totals.items() if t > args.budget}
        if over:
            if not args.json:
                for agent, amount in over.items():
                    print(
                        f"ctxdiet: {agent} is {amount:,} tokens over "
                        f"the {args.budget:,} budget",
                        file=sys.stderr,
                    )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
