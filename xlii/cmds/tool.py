"""`xlii tool` — compile and invoke offline, evidence-backed replay tools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from xlii.tool_maker import (
    BundleError,
    CallRefusal,
    ToolMakerError,
    call_tool,
    compile_har,
    list_tools,
)


def register(sub) -> None:
    parser = sub.add_parser(
        "tool",
        help="Compile an existing HAR into offline read-only replay tools.",
        description="Make and invoke conservative local replay tools from an existing HAR. "
                    "No live capture, network calls, or generated writes.",
    )
    commands = parser.add_subparsers(dest="tool_command", required=True)

    make = commands.add_parser("make", help="Compile a HAR into a new replay bundle")
    make.add_argument("source", help="Existing HAR file")
    make.add_argument("output", help="New output directory; never overwritten")
    make.add_argument("--name", required=True, help="Bundle name")
    make.set_defaults(func=cmd_make)

    list_parser = commands.add_parser("list", help="List a replay bundle's tools and closed arguments")
    list_parser.add_argument("bundle", help="Replay bundle directory")
    list_parser.set_defaults(func=cmd_list)

    call = commands.add_parser("call", help="Invoke one recorded tool entirely offline")
    call.add_argument("bundle", help="Replay bundle directory")
    call.add_argument("name", help="Generated tool name")
    call.add_argument("arguments", help="JSON object containing recorded arguments")
    call.set_defaults(func=cmd_call)


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_make(args: argparse.Namespace) -> int:
    try:
        built = compile_har(args.source, args.output, args.name)
    except (ToolMakerError, OSError) as exc:
        print(f"tool make: {exc}", file=sys.stderr)
        return 1
    _print_json({
        "bundle": str(Path(args.output).resolve()),
        "tools": len(built.manifest["tools"]),
        "coverage": built.manifest["coverage"],
    })
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    try:
        result = list_tools(args.bundle)
    except ToolMakerError as exc:
        print(f"tool list: {exc}", file=sys.stderr)
        return 3
    _print_json(result)
    return 0


def cmd_call(args: argparse.Namespace) -> int:
    try:
        arguments = json.loads(args.arguments)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"tool call: arguments are not valid JSON: {exc}", file=sys.stderr)
        return 3
    if not isinstance(arguments, dict):
        print("tool call: arguments must be a JSON object", file=sys.stderr)
        return 3
    try:
        result = call_tool(args.bundle, args.name, arguments)
    except CallRefusal as exc:
        print(f"tool call: {exc}", file=sys.stderr)
        return 2
    except (BundleError, ToolMakerError) as exc:
        print(f"tool call: {exc}", file=sys.stderr)
        return 3
    _print_json(result)
    return 0
