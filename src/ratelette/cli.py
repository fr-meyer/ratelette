from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from typing import Sequence, TextIO

from ratelette import __version__
from ratelette.airbnb_reconciliation import (
    render_airbnb_reconciliation_json,
    render_airbnb_reconciliation_text,
)
from ratelette.comparison import render_price_comparison_json, render_price_comparison_text
from ratelette.evidence.workspace import EvidenceWorkspaceError, load_local_evidence_bundle
from ratelette.plans import PlanRefusal, build_plan_envelope, render_plan_json, render_plan_text
from ratelette.recommendations import (
    build_price_recommendations,
    recommendations_to_proposed_targets,
)
from ratelette.review_reports import (
    build_plan_review_report,
    render_plan_review_json,
    render_plan_review_text,
)
from ratelette.trust import (
    build_evidence_trust_report,
    render_evidence_trust_json,
    render_evidence_trust_text,
)


READ_ONLY_COMMANDS = {
    "snapshot": "Collect provider and local evidence snapshots in read-only mode.",
    "analyze": "Analyze evidence and pricing ranges without proposing writes.",
    "plan": "Build a reviewable pricing plan without applying changes.",
    "diff": "Compare trusted current state against a proposed plan.",
}

ANALYZE_REPORTS = ("summary", "price-comparison", "airbnb-reconciliation", "trust")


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
        if command == "analyze":
            command_parser.add_argument(
                "--evidence-manifest",
                help="Path to a private local evidence manifest JSON file.",
            )
            command_parser.add_argument(
                "--report",
                choices=ANALYZE_REPORTS,
                default="summary",
                help="Report to generate when --evidence-manifest is provided.",
            )
            command_parser.add_argument(
                "--reference-date",
                help="ISO date used for freshness checks.",
            )
            command_parser.add_argument(
                "--max-evidence-age-days",
                type=int,
                help="Flag or reject stale evidence older than this many days.",
            )
        if command == "plan":
            command_parser.add_argument(
                "--evidence-manifest",
                help="Path to a private local evidence manifest JSON file.",
            )
            command_parser.add_argument(
                "--reference-date",
                help="ISO date used for freshness checks.",
            )
            command_parser.add_argument(
                "--max-evidence-age-days",
                type=int,
                help="Refuse plan proposals whose evidence is older than this many days.",
            )
            command_parser.add_argument(
                "--large-delta-percent",
                default="0.20",
                help="Decimal threshold for large-delta risk flags, for example 0.20.",
            )
            command_parser.add_argument(
                "--report",
                choices=("envelope", "review"),
                default="envelope",
                help="Plan output shape when --evidence-manifest is provided.",
            )
            command_parser.add_argument(
                "--top-limit",
                type=int,
                default=20,
                help="Maximum number of top actions in review reports.",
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


def write_json(payload: object, stdout: TextIO) -> None:
    json.dump(payload, stdout, indent=2, sort_keys=True)
    stdout.write("\n")


def write_summary_text(payload: dict[str, object], stdout: TextIO) -> None:
    counts = payload["counts"]
    stdout.write("Ratelette evidence summary\n")
    stdout.write("Mode: read-only\n")
    stdout.write("Writes enabled: no\n")
    stdout.write(f"Listing: {payload['listing_id']}\n")
    if payload.get("property_id"):
        stdout.write(f"Property: {payload['property_id']}\n")
    stdout.write(f"Ranges: {counts['ranges']}\n")
    stdout.write(f"Current prices: {counts['current_prices']}\n")
    stdout.write(f"Airbnb tips: {counts['airbnb_tips']}\n")


def run_analyze_from_manifest(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    try:
        bundle = load_local_evidence_bundle(
            args.evidence_manifest,
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
        )
    except EvidenceWorkspaceError as exc:
        stderr.write(f"ratelette analyze: {exc}\n")
        return 2

    if args.report == "summary":
        payload = bundle.summary()
        write_json(payload, stdout) if args.format == "json" else write_summary_text(payload, stdout)
        return 0

    if args.report == "price-comparison":
        report = bundle.compare_prices(
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
        )
        stdout.write(render_price_comparison_json(report) if args.format == "json" else render_price_comparison_text(report))
        return 0

    if args.report == "airbnb-reconciliation":
        report = bundle.reconcile_airbnb_tips()
        stdout.write(
            render_airbnb_reconciliation_json(report)
            if args.format == "json"
            else render_airbnb_reconciliation_text(report)
        )
        return 0

    if args.report == "trust":
        report = build_evidence_trust_report(
            bundle,
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
        )
        stdout.write(render_evidence_trust_json(report) if args.format == "json" else render_evidence_trust_text(report))
        return 0

    stderr.write(f"ratelette analyze: unsupported report {args.report}\n")
    return 2


def run_plan_from_manifest(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    try:
        bundle = load_local_evidence_bundle(args.evidence_manifest)
        trust = build_evidence_trust_report(
            bundle,
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
        )
        if not trust.reviewable:
            raise PlanRefusal([f"evidence is not reviewable: {', '.join(trust.issues)}"])
        comparison = bundle.compare_prices(
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
        )
        airbnb = bundle.reconcile_airbnb_tips()
        recommendations = build_price_recommendations(comparison, airbnb)
        plan = build_plan_envelope(
            comparison,
            recommendations_to_proposed_targets(recommendations),
            trusted_current_state=True,
            large_delta_percent=args.large_delta_percent,
        )
    except (EvidenceWorkspaceError, PlanRefusal, ValueError) as exc:
        stderr.write(f"ratelette plan: {exc}\n")
        return 2

    if args.report == "review":
        try:
            report = build_plan_review_report(
                plan,
                reference_date=args.reference_date,
                top_limit=args.top_limit,
            )
        except ValueError as exc:
            stderr.write(f"ratelette plan: {exc}\n")
            return 2
        stdout.write(render_plan_review_json(report) if args.format == "json" else render_plan_review_text(report))
        return 0

    stdout.write(render_plan_json(plan) if args.format == "json" else render_plan_text(plan))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "analyze" and args.evidence_manifest:
        return run_analyze_from_manifest(args, sys.stdout, sys.stderr)
    if args.command == "plan" and args.evidence_manifest:
        return run_plan_from_manifest(args, sys.stdout, sys.stderr)
    result = build_result(args)
    write_result(result, args.format, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
