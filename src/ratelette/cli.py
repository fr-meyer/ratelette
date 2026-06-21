from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from typing import Sequence, TextIO

from ratelette import __version__


READ_ONLY_COMMANDS = {
    "snapshot": "Collect provider and local evidence snapshots in read-only mode.",
    "analyze": "Analyze evidence and pricing ranges without proposing writes.",
    "plan": "Build a reviewable pricing plan without applying changes.",
    "diff": "Compare trusted current state against a proposed plan.",
}


@dataclass(frozen=True)
class CommandResult:
    command: str
    status: str
    mode: str
    writes_enabled: bool
    listing: str | None
    property_id: str | None
    message: str


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ratelette",
        description="Safe read-only CLI for Ratelette pricing workflows.",
    )
    parser.add_argument("--version", action="version", version=f"ratelette {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)
    for command, help_text in READ_ONLY_COMMANDS.items():
        command_parser = subparsers.add_parser(command, help=help_text, description=help_text)
        command_parser.add_argument("--listing", help="Provider listing identifier to scope the read-only operation.")
        command_parser.add_argument("--property-id", help="Internal property identifier to scope the read-only operation.")
        command_parser.add_argument(
            "--format",
            choices=("text", "json"),
            default="text",
            help="Output format.",
        )
    return parser


def build_result(args: argparse.Namespace) -> CommandResult:
    return CommandResult(
        command=args.command,
        status="planned",
        mode="read-only",
        writes_enabled=False,
        listing=args.listing,
        property_id=args.property_id,
        message=READ_ONLY_COMMANDS[args.command],
    )


def write_result(result: CommandResult, output_format: str, stdout: TextIO) -> None:
    if output_format == "json":
        json.dump(asdict(result), stdout, indent=2, sort_keys=True)
        stdout.write("\n")
        return

    stdout.write(f"Ratelette {result.command}\n")
    stdout.write(f"Status: {result.status}\n")
    stdout.write(f"Mode: {result.mode}\n")
    stdout.write("Writes enabled: no\n")
    if result.listing:
        stdout.write(f"Listing: {result.listing}\n")
    if result.property_id:
        stdout.write(f"Property: {result.property_id}\n")
    stdout.write(f"{result.message}\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result = build_result(args)
    write_result(result, args.format, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
