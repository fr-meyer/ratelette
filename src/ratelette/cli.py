from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence, TextIO

from ratelette import __version__
from ratelette.airbnb_reconciliation import (
    render_airbnb_reconciliation_json,
    render_airbnb_reconciliation_text,
)
from ratelette.airbnb_capture import build_airbnb_capture_workflow, render_airbnb_capture_csv
from ratelette.approval_ledger import (
    append_approval_entry,
    approval_entry_from_plan_file,
    load_approval_entries,
    load_plan_payload,
    render_approval_ledger_json,
    render_approval_ledger_text,
)
from ratelette.approval_export import (
    render_approval_export_json,
    render_approval_export_text,
    write_approval_export_package,
)
from ratelette.booking_history import (
    render_booking_history_json,
    render_booking_history_text,
)
from ratelette.apply_dry_run import (
    SUPPORTED_DRY_RUN_PROVIDERS,
    render_apply_dry_run_json,
    render_apply_dry_run_text,
    write_apply_dry_run,
)
from ratelette.apply_evidence import (
    STATUS_VERIFIED,
    render_apply_evidence_json,
    render_apply_evidence_text,
    write_apply_evidence_report,
)
from ratelette.comparison import render_price_comparison_json, render_price_comparison_text
from ratelette.daily_workflow import (
    build_daily_workflow_plan,
    render_daily_workflow_json,
    render_daily_workflow_text,
    write_daily_workflow,
)
from ratelette.evidence.workspace import EvidenceWorkspaceError, load_local_evidence_bundle
from ratelette.live_apply_gate import (
    render_live_apply_gate_json,
    render_live_apply_gate_text,
    write_live_apply_gate_report,
)
from ratelette.connectors.nowistay import NowistayClient, NowistayCredentials, NowistayError
from ratelette.nowistay_live import fetch_nowistay_live_refresh
from ratelette.nowistay_refresh import normalize_nowistay_input_file, render_current_prices_csv
from ratelette.openclaw_auth import (
    DEFAULT_OPENCLAW_AUTH_PROFILES_PATH,
    DEFAULT_OPENCLAW_CONFIG_PATH,
    DEFAULT_PRICELABS_AUTH_PROFILE,
    OpenClawAuthError,
    env_value,
    resolve_auth_profile_credential,
)
from ratelette.operator import (
    LocalFakePriceLabsTransport,
    build_operator_apply_approved_package,
    build_operator_check_sync_package,
    build_operator_prepare_package,
    render_operator_apply_approved_json,
    render_operator_apply_approved_text,
    render_operator_check_sync_json,
    render_operator_check_sync_text,
    render_operator_prepare_json,
    render_operator_prepare_text,
    write_operator_apply_approved_package,
    write_operator_check_sync_package,
    write_operator_prepare_package,
)
from ratelette.plans import PlanRefusal, build_plan_envelope, render_plan_json, render_plan_text
from ratelette.connectors.pricelabs import DEFAULT_BASE_URL, PriceLabsClient, PriceLabsCredentials, PriceLabsError
from ratelette.pricelabs_refresh import fetch_pricelabs_live_refresh
from ratelette.pricelabs_writer import PriceLabsOverrideWriter
from ratelette.range_generation import render_generated_ranges_json, render_generated_ranges_text
from ratelette.recommendations import (
    build_price_recommendations,
    recommendations_to_proposed_targets,
)
from ratelette.scheduler_requests import (
    SchedulerExecutionError,
    build_operator_scheduler_request_package,
    execute_scheduler_request_artifact,
    render_operator_scheduler_request_json,
    render_operator_scheduler_request_text,
    write_operator_scheduler_request_package,
)
from ratelette.six_month_review import (
    build_six_month_review,
    load_airbnb_tips_file,
    load_local_ranges_file,
    load_nowistay_state_file,
    load_pricelabs_state_file,
    render_six_month_review_text,
    write_six_month_review_package,
)
from ratelette.review_reports import (
    build_plan_review_report,
    render_plan_review_json,
    render_plan_review_text,
)
from ratelette.report_pack import (
    STATUS_COMPLETE,
    build_current_state_report_pack,
    render_report_pack_json,
    render_report_pack_text,
)
from ratelette.strategy import load_strategy_config_file, render_strategy_ranges_json, render_strategy_ranges_text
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
    "approval": "Record or list local approval ledger entries without provider writes.",
    "pack": "Generate a private current-state report pack without provider writes.",
    "export-approval": "Write a private approval-review package without provider writes.",
    "workflow": "Build private daily workflow manifests without provider writes.",
}

ANALYZE_REPORTS = (
    "summary",
    "price-comparison",
    "airbnb-reconciliation",
    "trust",
    "booking-history",
    "generated-ranges",
    "strategy-ranges",
)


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
            command_parser.add_argument(
                "--range-floor-ratio",
                default="0.85",
                help="Floor ratio used by --report generated-ranges.",
            )
            command_parser.add_argument(
                "--range-ceiling-ratio",
                default="1.20",
                help="Ceiling ratio used by --report generated-ranges.",
            )
            command_parser.add_argument(
                "--strategy-config",
                help="Private strategy config JSON used by --report strategy-ranges.",
            )
        if command == "snapshot":
            command_parser.add_argument(
                "--nowistay-input",
                "--nowistay-export",
                dest="nowistay_input",
                help=(
                    "Path to private local Nowistay calendar JSON input to normalize. "
                    "Deprecated alias: --nowistay-export."
                ),
            )
            command_parser.add_argument(
                "--nowistay-live",
                action="store_true",
                help="Call the read-only Nowistay Public REST calendar endpoint.",
            )
            command_parser.add_argument(
                "--nowistay-client-id-env",
                default="NOWISTAY_CLIENT_ID",
                help="Environment variable containing the Nowistay client ID.",
            )
            command_parser.add_argument(
                "--nowistay-client-secret-env",
                default="NOWISTAY_CLIENT_SECRET",
                help="Environment variable containing the Nowistay client secret.",
            )
            command_parser.add_argument(
                "--nowistay-client-id-file",
                default=env_value("NOWISTAY_CLIENT_ID_FILE"),
                help="Private file containing the Nowistay client ID when its environment variable is absent.",
            )
            command_parser.add_argument(
                "--nowistay-client-secret-file",
                default=env_value("NOWISTAY_CLIENT_SECRET_FILE"),
                help="Private file containing the Nowistay client secret when its environment variable is absent.",
            )
            command_parser.add_argument(
                "--pricelabs-live",
                action="store_true",
                help="Call the live PriceLabs read-only snapshot routes.",
            )
            command_parser.add_argument(
                "--airbnb-capture-workflow",
                action="store_true",
                help="Create a read-only Airbnb price-tip capture workflow template.",
            )
            command_parser.add_argument(
                "--pms",
                help="PriceLabs PMS identifier for the listing, for example channex.",
            )
            command_parser.add_argument(
                "--pricelabs-api-key-env",
                default="PRICELABS_API_KEY",
                help="Environment variable name containing the PriceLabs API key.",
            )
            command_parser.add_argument(
                "--pricelabs-api-key-file",
                default=env_value("PRICELABS_API_KEY_FILE"),
                help="Read the PriceLabs API key from this private file if the environment variable is absent.",
            )
            command_parser.add_argument(
                "--pricelabs-auth-profile",
                default=env_value("PRICELABS_AUTH_PROFILE"),
                help="OpenClaw auth profile to resolve if the PriceLabs env var is absent.",
            )
            command_parser.add_argument(
                "--pricelabs-auth-profiles-path",
                default=env_value("PRICELABS_AUTH_PROFILES_PATH", DEFAULT_OPENCLAW_AUTH_PROFILES_PATH),
                help="OpenClaw SQLite auth store or legacy auth profiles JSON path used with --pricelabs-auth-profile.",
            )
            command_parser.add_argument(
                "--openclaw-config-path",
                default=env_value("OPENCLAW_CONFIG_PATH", DEFAULT_OPENCLAW_CONFIG_PATH),
                help="OpenClaw config JSON path used to resolve SecretRef-backed auth profiles.",
            )
            command_parser.add_argument(
                "--pricelabs-base-url",
                default=DEFAULT_BASE_URL,
                help="PriceLabs API base URL. Defaults to the production customer API.",
            )
            command_parser.add_argument(
                "--include-neighborhood",
                action="store_true",
                help="Include the read-only PriceLabs neighborhood data endpoint.",
            )
            command_parser.add_argument(
                "--reason",
                action="store_true",
                help="Request PriceLabs listing price reasons when supported by the read-only API.",
            )
            command_parser.add_argument(
                "--observed-at",
                help="ISO datetime when the provider evidence was captured.",
            )
            command_parser.add_argument(
                "--currency",
                default="EUR",
                help="Default 3-letter currency for rows that omit a currency.",
            )
            command_parser.add_argument(
                "--date",
                action="append",
                dest="capture_dates",
                default=[],
                help="Airbnb stay date to include in a capture template. May be repeated.",
            )
            command_parser.add_argument(
                "--start-date",
                help="First Airbnb stay date to include in a capture template.",
            )
            command_parser.add_argument(
                "--end-date",
                help="Last Airbnb stay date to include in a capture template.",
            )
            command_parser.add_argument(
                "--screenshot-prefix",
                default="screenshots/airbnb",
                help="Local screenshot reference prefix for Airbnb capture templates.",
            )
            command_parser.add_argument(
                "--evidence-ref",
                help="Private evidence reference to record in normalized outputs.",
            )
            command_parser.add_argument(
                "--output-airbnb-template",
                help="Write Airbnb price-tip capture CSV template to this private path.",
            )
            command_parser.add_argument(
                "--output-current-prices",
                help="Write normalized current-price evidence CSV to this private path.",
            )
            command_parser.add_argument(
                "--output-state",
                help="Write normalized Nowistay current-state JSON to this private path.",
            )
            command_parser.add_argument(
                "--recurring-run-root",
                help="Private scheduler run directory to rotate before reusing fixed output paths.",
            )
            command_parser.add_argument(
                "--recurring-run-archive-root",
                help="Private sibling directory that preserves earlier recurring scheduler runs.",
            )
        if command == "approval":
            command_parser.add_argument(
                "--ledger",
                help="Path to a private approval ledger JSONL file.",
            )
            command_parser.add_argument(
                "--record",
                action="store_true",
                help="Append one approval record to --ledger.",
            )
            command_parser.add_argument(
                "--plan",
                help="Path to the plan envelope JSON being approved or rejected.",
            )
            command_parser.add_argument(
                "--approver",
                help="Human approver name or identifier for audit purposes.",
            )
            command_parser.add_argument(
                "--decision",
                choices=("approved", "rejected", "needs-changes"),
                help="Approval decision to record.",
            )
            command_parser.add_argument(
                "--decided-at",
                help="ISO datetime for the decision. Defaults to now.",
            )
            command_parser.add_argument(
                "--note",
                help="Optional private audit note.",
            )
            command_parser.add_argument(
                "--evidence-ref",
                action="append",
                dest="evidence_refs",
                default=[],
                help="Evidence reference to attach to the approval record. May be repeated.",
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
            command_parser.add_argument(
                "--bucket-limit",
                type=int,
                default=10,
                help="Maximum number of items per action bucket in review reports.",
            )
        if command == "pack":
            command_parser.add_argument(
                "--evidence-manifest",
                help="Path to a private local evidence manifest JSON file.",
            )
            command_parser.add_argument(
                "--output-dir",
                help="Private directory where report pack artifacts will be written.",
            )
            command_parser.add_argument(
                "--reference-date",
                help="ISO date used for freshness checks.",
            )
            command_parser.add_argument(
                "--max-evidence-age-days",
                type=int,
                help="Refuse plan/review outputs when evidence is older than this many days.",
            )
            command_parser.add_argument(
                "--large-delta-percent",
                default="0.20",
                help="Decimal threshold for large-delta risk flags, for example 0.20.",
            )
            command_parser.add_argument(
                "--top-limit",
                type=int,
                default=20,
                help="Maximum number of top actions in review reports.",
            )
            command_parser.add_argument(
                "--bucket-limit",
                type=int,
                default=10,
                help="Maximum number of items per action bucket in review reports.",
            )
        if command == "export-approval":
            command_parser.add_argument(
                "--plan",
                help="Path to a private plan envelope JSON file.",
            )
            command_parser.add_argument(
                "--safety-report",
                help="Optional path to a private plan safety report JSON file.",
            )
            command_parser.add_argument(
                "--output-dir",
                help="Private directory where approval package artifacts will be written.",
            )
            command_parser.add_argument(
                "--evidence-link",
                action="append",
                default=[],
                help="Private evidence link/reference to include. May be repeated.",
            )
        if command == "workflow":
            command_parser.add_argument(
                "--daily-snapshot",
                action="store_true",
                help="Build a private daily snapshot/report workflow manifest.",
            )
            command_parser.add_argument(
                "--operator-scheduler-requests",
                action="store_true",
                help="Build draft OpenClaw cron request artifacts for Ratelette operator sync checks.",
            )
            command_parser.add_argument(
                "--work-dir",
                help="Private root directory for workflow artifacts.",
            )
            command_parser.add_argument(
                "--run-date",
                help="ISO date for the workflow run.",
            )
            command_parser.add_argument(
                "--observed-at",
                help="ISO datetime for evidence captured by the workflow.",
            )
            command_parser.add_argument(
                "--evidence-manifest",
                help="Private evidence manifest path used by workflow analysis/report steps.",
            )
            command_parser.add_argument(
                "--plan",
                help="Private review-only plan JSON used by operator sync scheduler requests.",
            )
            command_parser.add_argument(
                "--strategy-config",
                help="Private strategy config JSON used by the strategy-range step.",
            )
            command_parser.add_argument(
                "--pms",
                default="channex",
                help="PriceLabs PMS identifier for the read-only snapshot step.",
            )
            command_parser.add_argument(
                "--pricelabs-api-key-env",
                default="PRICELABS_API_KEY",
                help="Environment variable name used by the PriceLabs read-only snapshot step.",
            )
            command_parser.add_argument(
                "--pricelabs-auth-profile",
                default=env_value("PRICELABS_AUTH_PROFILE", DEFAULT_PRICELABS_AUTH_PROFILE),
                help="OpenClaw auth profile used by generated PriceLabs snapshot steps.",
            )
            command_parser.add_argument(
                "--pricelabs-auth-profiles-path",
                default=env_value("PRICELABS_AUTH_PROFILES_PATH", DEFAULT_OPENCLAW_AUTH_PROFILES_PATH),
                help="OpenClaw auth profiles JSON path used by generated PriceLabs snapshot steps.",
            )
            command_parser.add_argument(
                "--openclaw-config-path",
                default=env_value("OPENCLAW_CONFIG_PATH", DEFAULT_OPENCLAW_CONFIG_PATH),
                help="OpenClaw config JSON path used by generated PriceLabs snapshot steps.",
            )
            command_parser.add_argument(
                "--airbnb-window-days",
                type=int,
                default=30,
                help="Number of days after --run-date to include in the Airbnb capture template.",
            )
            command_parser.add_argument(
                "--daily-cron",
                default="15 9,21 * * *",
                help="Cron expression for the draft daily Ratelette sync monitor request.",
            )
            command_parser.add_argument(
                "--schedule-timezone",
                default="Asia/Seoul",
                help="IANA timezone for draft cron schedules.",
            )
            command_parser.add_argument(
                "--post-write-at",
                help="ISO datetime used as the base for draft +30m/+2h/next-morning delayed checks.",
            )
            command_parser.add_argument(
                "--output-workflow",
                help="Write the daily workflow JSON manifest to this private path.",
            )
            command_parser.add_argument(
                "--output-scheduler-requests",
                help="Private directory where draft operator scheduler request artifacts will be written.",
            )
    operator_help = "Build approval-gated operator artifacts; provider writes are disabled except approved future modes."
    operator_parser = subparsers.add_parser("operator", help=operator_help, description=operator_help)
    operator_parser.add_argument("--listing", help="Provider listing identifier to scope the operator operation.")
    operator_parser.add_argument("--property-id", help="Internal property identifier to scope the operator operation.")
    operator_mode = operator_parser.add_mutually_exclusive_group(required=True)
    operator_mode.add_argument(
        "--prepare",
        action="store_true",
        help="Generate a local approval package from private evidence without provider writes.",
    )
    operator_mode.add_argument(
        "--apply-approved",
        action="store_true",
        help="Reserved for the future approved PriceLabs writer runner.",
    )
    operator_mode.add_argument(
        "--check-sync",
        action="store_true",
        help="Reserved for future read-only propagation checks.",
    )
    operator_mode.add_argument(
        "--six-month-review",
        action="store_true",
        help="Generate a read-only six-month fixed-tip/minmax review package.",
    )
    operator_mode.add_argument(
        "--run-scheduler-request",
        action="store_true",
        help="Execute one reviewed read-only scheduler request under its whole-workflow lock.",
    )
    operator_parser.add_argument(
        "--scheduler-request",
        help="Path to the reviewed scheduler request artifact for --run-scheduler-request.",
    )
    operator_parser.add_argument(
        "--scheduler-request-sha256",
        help=(
            "Trusted SHA-256 of the reviewed scheduler execution contract for "
            "--run-scheduler-request."
        ),
    )
    operator_parser.add_argument(
        "--evidence-manifest",
        help="Path to a private local evidence manifest JSON file.",
    )
    operator_parser.add_argument(
        "--plan",
        help="Path to a private review-only plan JSON file.",
    )
    operator_parser.add_argument(
        "--pricelabs-state",
        help="Path to a private normalized PriceLabs current-state JSON file for --check-sync.",
    )
    operator_parser.add_argument(
        "--nowistay-state",
        help="Path to a private normalized Nowistay current-state JSON file for --check-sync.",
    )
    operator_parser.add_argument(
        "--ranges",
        help="Path to local range CSV/JSON used by --six-month-review.",
    )
    operator_parser.add_argument(
        "--airbnb-tips",
        action="append",
        default=[],
        help="Optional Airbnb price-tip CSV/JSON used by --six-month-review. May be repeated; later files win per date.",
    )
    operator_parser.add_argument(
        "--start-date",
        help="First stay date for --six-month-review. Defaults to generated-at date.",
    )
    operator_parser.add_argument(
        "--end-date",
        help="Last stay date for --six-month-review. Defaults to start date plus review months.",
    )
    operator_parser.add_argument(
        "--review-months",
        type=int,
        default=6,
        help="Months after --start-date to include when --end-date is omitted.",
    )
    operator_parser.add_argument(
        "--currency",
        default="EUR",
        help="Default currency for local range rows used by --six-month-review.",
    )
    operator_parser.add_argument(
        "--approval-ledger",
        help="Path to a private approval ledger JSONL file.",
    )
    operator_parser.add_argument(
        "--output-dir",
        help="Private directory where operator artifacts will be written.",
    )
    operator_parser.add_argument(
        "--pms",
        help="PriceLabs PMS identifier for six-month review and apply-approved.",
    )
    operator_parser.add_argument(
        "--exact-listing",
        help="Exact listing ID allowed by apply-approved.",
    )
    operator_parser.add_argument(
        "--exact-date",
        action="append",
        default=[],
        help="Exact stay date allowed by apply-approved. May be repeated.",
    )
    operator_parser.add_argument(
        "--execution-id",
        help="Execution ID for apply-approved artifacts.",
    )
    operator_parser.add_argument(
        "--after-snapshot-path",
        help="Future after-snapshot artifact path for apply-approved evidence.",
    )
    operator_parser.add_argument(
        "--fake-transport",
        action="store_true",
        help="Use the local fake PriceLabs transport. Required for Slice B.",
    )
    operator_parser.add_argument(
        "--reference-date",
        help="ISO date used for freshness checks.",
    )
    operator_parser.add_argument(
        "--max-evidence-age-days",
        type=int,
        help="Refuse or hold stale evidence older than this many days.",
    )
    operator_parser.add_argument(
        "--large-delta-percent",
        default="0.20",
        help="Decimal threshold for large-delta warning flags, for example 0.20.",
    )
    operator_parser.add_argument(
        "--generated-at",
        help="ISO datetime for deterministic operator artifacts.",
    )
    operator_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )
    apply_help = "Generate local apply evidence. Live provider writes are disabled."
    apply_parser = subparsers.add_parser("apply", help=apply_help, description=apply_help)
    apply_mode = apply_parser.add_mutually_exclusive_group()
    apply_mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate local dry-run artifacts without provider writes.",
    )
    apply_mode.add_argument(
        "--live-gate",
        action="store_true",
        help="Validate live-apply gates and write a local report without provider execution.",
    )
    apply_mode.add_argument(
        "--evidence-report",
        action="store_true",
        help="Compare local before/after state files and write after-snapshot evidence without provider execution.",
    )
    apply_parser.add_argument(
        "--plan",
        help="Path to a private review-only plan envelope JSON file.",
    )
    apply_parser.add_argument(
        "--output-dir",
        help="Private directory for the selected mode's local evidence files.",
    )
    apply_parser.add_argument(
        "--provider",
        choices=SUPPORTED_DRY_RUN_PROVIDERS,
        default="provider-neutral",
        help="Provider payload preview or live-gate target. Does not enable provider writes.",
    )
    apply_parser.add_argument(
        "--approval-ledger",
        help="Private approval ledger JSONL path required by --live-gate.",
    )
    apply_parser.add_argument(
        "--gate-report",
        help="Private live gate report JSON path required by --evidence-report.",
    )
    apply_parser.add_argument(
        "--safety-report",
        help="Private plan safety report JSON path required by --live-gate.",
    )
    apply_parser.add_argument(
        "--evidence-manifest",
        help="Private evidence workspace manifest required by --live-gate.",
    )
    apply_parser.add_argument(
        "--nowistay-state",
        help="Private normalized read-only Nowistay state required by --live-gate.",
    )
    apply_parser.add_argument(
        "--pricelabs-state",
        help="Private normalized read-only PriceLabs state required by --live-gate.",
    )
    apply_parser.add_argument(
        "--exact-listing",
        help="Exact listing ID allowed by --live-gate.",
    )
    apply_parser.add_argument(
        "--exact-date",
        action="append",
        default=[],
        help="Exact stay date allowed by --live-gate. May be repeated.",
    )
    apply_parser.add_argument(
        "--pms",
        help="Provider PMS identifier required by PriceLabs live gates.",
    )
    apply_parser.add_argument(
        "--after-snapshot-path",
        help="Future after-snapshot artifact path required by --live-gate.",
    )
    apply_parser.add_argument(
        "--before-snapshot",
        help="Private before-state JSON path required by --evidence-report.",
    )
    apply_parser.add_argument(
        "--after-snapshot",
        help="Private after-snapshot/readback JSON path required by --evidence-report.",
    )
    apply_parser.add_argument(
        "--reference-date",
        help="Reference date for live-gate evidence freshness checks.",
    )
    apply_parser.add_argument(
        "--max-evidence-age-days",
        type=int,
        help="Maximum evidence age in days required by --live-gate.",
    )
    apply_parser.add_argument(
        "--generated-at",
        help="ISO datetime for deterministic dry-run evidence.",
    )
    apply_parser.add_argument(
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
    stdout.write(f"Booking history: {counts['booking_history']}\n")


def write_nowistay_snapshot_text(payload: dict[str, object], stdout: TextIO) -> None:
    summary = payload["summary"]
    outputs = payload["outputs"]
    stdout.write("Ratelette Nowistay snapshot\n")
    stdout.write("Mode: read-only\n")
    stdout.write("Writes enabled: no\n")
    stdout.write(f"Listing: {payload['listing_id']}\n")
    if payload.get("property_id"):
        stdout.write(f"Property: {payload['property_id']}\n")
    stdout.write(f"Items: {summary['items']}\n")
    stdout.write(f"Current prices: {summary['current_prices']}\n")
    stdout.write(f"Errors: {summary['errors']}\n")
    if outputs.get("current_prices"):
        stdout.write(f"Current-price output: {outputs['current_prices']}\n")
    if outputs.get("state"):
        stdout.write(f"State output: {outputs['state']}\n")


def write_pricelabs_snapshot_text(payload: dict[str, object], stdout: TextIO) -> None:
    summary = payload["summary"]
    outputs = payload["outputs"]
    stdout.write("Ratelette PriceLabs snapshot\n")
    stdout.write("Mode: read-only\n")
    stdout.write("Writes enabled: no\n")
    stdout.write(f"Listing: {payload['listing_id']}\n")
    stdout.write(f"PMS: {payload['pms']}\n")
    if payload.get("property_id"):
        stdout.write(f"Property: {payload['property_id']}\n")
    stdout.write(f"Items: {summary['items']}\n")
    stdout.write(f"Current prices: {summary['current_prices']}\n")
    stdout.write(f"Errors: {summary['errors']}\n")
    if outputs.get("current_prices"):
        stdout.write(f"Current-price output: {outputs['current_prices']}\n")
    if outputs.get("state"):
        stdout.write(f"State output: {outputs['state']}\n")


def write_airbnb_capture_workflow_text(payload: dict[str, object], stdout: TextIO) -> None:
    summary = payload["summary"]
    outputs = payload["outputs"]
    stdout.write("Ratelette Airbnb capture workflow\n")
    stdout.write("Mode: read-only\n")
    stdout.write("Writes enabled: no\n")
    stdout.write(f"Listing: {payload['listing_id']}\n")
    if payload.get("property_id"):
        stdout.write(f"Property: {payload['property_id']}\n")
    stdout.write(f"Dates: {summary['dates']}\n")
    stdout.write(f"Window: {summary['date_window']['start']} to {summary['date_window']['end']}\n")
    if outputs.get("template"):
        stdout.write(f"Template output: {outputs['template']}\n")
    if outputs.get("state"):
        stdout.write(f"State output: {outputs['state']}\n")


def write_text_file(path: str | Path, text: str) -> Path:
    output_path = Path(path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(text, encoding="utf-8")
    return output_path


def write_new_private_text_file(path: str | Path, text: str) -> Path:
    output_path = Path(os.path.abspath(os.fspath(Path(path).expanduser())))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    file_descriptor = os.open(output_path, flags, 0o600)
    try:
        os.fchmod(file_descriptor, 0o600)
        info = os.fstat(file_descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            raise OSError("unsafe private output file")
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as stream:
            file_descriptor = -1
            stream.write(text)
    except BaseException:
        if file_descriptor >= 0:
            os.close(file_descriptor)
        try:
            output_path.unlink()
        except OSError:
            pass
        raise
    return output_path


def validate_new_private_output_paths(paths: list[str | Path]) -> list[Path]:
    """Reject collisions before any live provider request; creation still uses O_EXCL."""
    prepared: list[Path] = []
    for path in paths:
        output_path = Path(os.path.abspath(os.fspath(Path(path).expanduser())))
        if output_path in prepared:
            raise OSError("duplicate private output path")
        try:
            os.lstat(output_path)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError("private output already exists")
        prepared.append(output_path)
    return prepared


def write_new_private_text_files(
    pending: list[tuple[str | Path, str]],
) -> list[Path]:
    """Create a set of private outputs atomically from the caller's perspective."""
    prepared = validate_new_private_output_paths([path for path, _text in pending])
    for output_path in prepared:
        output_path.parent.mkdir(parents=True, exist_ok=True)

    created: list[Path] = []
    try:
        for output_path, (_path, text) in zip(prepared, pending, strict=True):
            created.append(write_new_private_text_file(output_path, text))
    except BaseException as exc:
        cleanup_failed = False
        for output_path in reversed(created):
            try:
                output_path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                cleanup_failed = True
        if cleanup_failed:
            raise OSError("failed to roll back partial private outputs") from exc
        raise
    return created


def recurring_run_roots(
    *, run_root: str | Path | None, archive_root: str | Path | None
) -> tuple[Path, Path] | None:
    """Validate an optional same-parent recurring-run rotation configuration."""
    if not run_root and not archive_root:
        return None
    if not run_root or not archive_root:
        raise OSError("recurring run root and archive root must be supplied together")
    current = Path(os.path.abspath(os.fspath(Path(run_root).expanduser())))
    archive = Path(os.path.abspath(os.fspath(Path(archive_root).expanduser())))
    if current == archive or current.parent != archive.parent:
        raise OSError("recurring run root and archive root must be distinct siblings")
    return current, archive


def prepare_recurring_run_root(
    run_root: str | Path,
    archive_root: str | Path,
    *,
    invocation_id: str | None = None,
) -> Path | None:
    """Create a fresh private run root, preserving an earlier run by atomic rename."""
    roots = recurring_run_roots(run_root=run_root, archive_root=archive_root)
    if roots is None:  # pragma: no cover - guarded by required arguments
        raise OSError("recurring run roots are required")
    current, archive = roots

    def require_private_directory(path: Path, label: str) -> None:
        info = os.lstat(path)
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise OSError(f"unsafe {label}")

    try:
        os.lstat(current)
    except FileNotFoundError:
        current.mkdir(parents=True, mode=0o700, exist_ok=False)
        require_private_directory(current, "recurring run root")
        return None
    require_private_directory(current, "recurring run root")

    try:
        os.lstat(archive)
    except FileNotFoundError:
        archive.mkdir(parents=True, mode=0o700, exist_ok=False)
    require_private_directory(archive, "recurring run archive root")

    archive_id = invocation_id or (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        + "-"
        + uuid.uuid4().hex
    )
    if (
        not archive_id
        or len(archive_id) > 128
        or any(
            character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
            for character in archive_id
        )
    ):
        raise OSError("invalid recurring run invocation id")
    destination = archive / archive_id
    try:
        os.lstat(destination)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("recurring run archive destination already exists")

    os.rename(current, destination)
    try:
        current.mkdir(mode=0o700, exist_ok=False)
        require_private_directory(current, "recurring run root")
    except BaseException as exc:
        try:
            os.rename(destination, current)
        except OSError:
            raise OSError("failed to restore recurring run root after rotation") from exc
        raise
    return destination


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

    if args.report == "booking-history":
        stdout.write(
            render_booking_history_json(bundle.booking_history)
            if args.format == "json"
            else render_booking_history_text(bundle.booking_history)
        )
        return 0

    if args.report == "generated-ranges":
        try:
            report = bundle.generate_price_ranges(
                floor_ratio=args.range_floor_ratio,
                ceiling_ratio=args.range_ceiling_ratio,
            )
        except ValueError as exc:
            stderr.write(f"ratelette analyze: {exc}\n")
            return 2
        stdout.write(
            render_generated_ranges_json(report)
            if args.format == "json"
            else render_generated_ranges_text(report)
        )
        return 0

    if args.report == "strategy-ranges":
        if not args.strategy_config:
            stderr.write("ratelette analyze: --strategy-config is required with --report strategy-ranges\n")
            return 2
        try:
            config = load_strategy_config_file(args.strategy_config)
            report = bundle.generate_strategy_ranges(
                config,
                floor_ratio=args.range_floor_ratio,
                ceiling_ratio=args.range_ceiling_ratio,
            )
        except ValueError as exc:
            stderr.write(f"ratelette analyze: {exc}\n")
            return 2
        stdout.write(
            render_strategy_ranges_json(report)
            if args.format == "json"
            else render_strategy_ranges_text(report)
        )
        return 0

    stderr.write(f"ratelette analyze: unsupported report {args.report}\n")
    return 2


def run_snapshot_from_nowistay_input(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    missing = []
    if not args.listing:
        missing.append("--listing")
    if not args.observed_at:
        missing.append("--observed-at")
    if missing:
        stderr.write(f"ratelette snapshot: {', '.join(missing)} required with --nowistay-input\n")
        return 2

    try:
        result = normalize_nowistay_input_file(
            args.nowistay_input,
            listing_id=args.listing,
            property_id=args.property_id,
            observed_at=args.observed_at,
            default_currency=args.currency,
            evidence_ref=args.evidence_ref,
        )
    except (OSError, ValueError) as exc:
        stderr.write(f"ratelette snapshot: {exc}\n")
        return 2

    if not result.ok:
        stderr.write("ratelette snapshot: Nowistay input normalization failed\n")
        for error in result.errors:
            stderr.write(f"  row {error.index}: {error.message}\n")
        return 2

    outputs: dict[str, str | None] = {"current_prices": None, "state": None}
    try:
        if args.output_current_prices:
            outputs["current_prices"] = str(
                write_text_file(args.output_current_prices, render_current_prices_csv(result.current_prices))
            )
        if args.output_state:
            outputs["state"] = str(
                write_text_file(
                    args.output_state,
                    json.dumps(result.as_dict(), indent=2, sort_keys=True) + "\n",
                )
            )
    except OSError as exc:
        stderr.write(f"ratelette snapshot: failed to write output: {exc}\n")
        return 2

    payload = result.as_dict()
    payload["writes_enabled"] = False
    payload["mode"] = "read-only"
    payload["outputs"] = outputs
    write_json(payload, stdout) if args.format == "json" else write_nowistay_snapshot_text(payload, stdout)
    return 0


def run_snapshot_from_nowistay_live(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    missing = []
    if not args.listing:
        missing.append("--listing")
    if not args.property_id:
        missing.append("--property-id")
    if not args.start_date:
        missing.append("--start-date")
    if not args.end_date:
        missing.append("--end-date")
    if missing:
        stderr.write(f"ratelette snapshot: {', '.join(missing)} required with --nowistay-live\n")
        return 2

    try:
        validate_new_private_output_paths([
            path for path in (args.output_current_prices, args.output_state) if path
        ])
    except OSError as exc:
        stderr.write(f"ratelette snapshot: failed to write output: {exc}\n")
        return 2

    client_id = resolve_private_value(
        label="Nowistay client ID",
        env_name=(args.nowistay_client_id_env or "").strip(),
        file_path=(args.nowistay_client_id_file or "").strip(),
        stderr=stderr,
    )
    client_secret = resolve_private_value(
        label="Nowistay client secret",
        env_name=(args.nowistay_client_secret_env or "").strip(),
        file_path=(args.nowistay_client_secret_file or "").strip(),
        stderr=stderr,
    )
    if client_id is None or client_secret is None:
        return 2

    try:
        property_id = int(args.property_id)
        client = NowistayClient(
            NowistayCredentials(client_id=client_id, client_secret=client_secret),
            allowed_property_ids={property_id},
        )
        result = fetch_nowistay_live_refresh(
            client,
            property_id=str(args.property_id),
            listing_id=args.listing,
            start=args.start_date,
            end=args.end_date,
            default_currency=args.currency,
            evidence_ref=args.evidence_ref or "nowistay-public-rest:calendar",
        )
    except (NowistayError, ValueError, TypeError) as exc:
        stderr.write(f"ratelette snapshot: {exc}\n")
        return 2

    if not result.ok:
        stderr.write("ratelette snapshot: Nowistay REST snapshot normalization failed\n")
        for error in result.current_state.errors:
            stderr.write(f"  row {error.index}: {error.message}\n")
        return 2

    state_payload = result.current_state.as_dict()
    state_payload.update(
        {
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": result.as_dict(include_snapshot=False)["provider_contract"],
            "receipts": result.receipts,
        }
    )
    outputs: dict[str, str | None] = {"current_prices": None, "state": None}
    pending_outputs: list[tuple[str, str | Path, str]] = []
    if args.output_current_prices:
        pending_outputs.append(
            (
                "current_prices",
                args.output_current_prices,
                render_current_prices_csv(result.current_state.current_prices),
            )
        )
    if args.output_state:
        pending_outputs.append(
            (
                "state",
                args.output_state,
                json.dumps(state_payload, indent=2, sort_keys=True) + "\n",
            )
        )
    try:
        written_outputs = write_new_private_text_files(
            [(path, text) for _key, path, text in pending_outputs]
        )
    except OSError as exc:
        stderr.write(f"ratelette snapshot: failed to write output: {exc}\n")
        return 2
    for (key, _path, _text), output_path in zip(
        pending_outputs, written_outputs, strict=True
    ):
        outputs[key] = str(output_path)

    payload = result.current_state.as_dict()
    payload.update(
        {
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": result.as_dict(include_snapshot=False)["provider_contract"],
            "receipts": result.receipts,
            "outputs": outputs,
        }
    )
    write_json(payload, stdout) if args.format == "json" else write_nowistay_snapshot_text(payload, stdout)
    return 0


def read_private_value_file(path: str | Path, *, max_bytes: int = 16_384) -> str:
    """Read one owner-private regular file without following its final symlink."""
    file_path = Path(path).expanduser()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(file_path, flags)
    try:
        before = os.fstat(descriptor)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.getuid()
            or before.st_nlink != 1
            or before.st_mode & 0o077
            or before.st_size > max_bytes
        ):
            raise OSError("unsafe private credential file")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(max_bytes + 1)
        after = os.fstat(descriptor)
        if (
            len(raw) > max_bytes
            or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
        ):
            raise OSError("unstable private credential file")
    finally:
        os.close(descriptor)
    return raw.decode("utf-8", errors="strict").strip()


def resolve_private_value(
    *, label: str, env_name: str, file_path: str, stderr: TextIO
) -> str | None:
    if not env_name:
        stderr.write(f"ratelette snapshot: {label} environment variable name is required\n")
        return None
    value = os.environ.get(env_name)
    if value:
        return value
    if file_path:
        try:
            value = read_private_value_file(file_path)
        except (OSError, UnicodeError):
            stderr.write(f"ratelette snapshot: could not read private {label} file\n")
            return None
        if value:
            return value
        stderr.write(f"ratelette snapshot: private {label} file is empty\n")
        return None
    stderr.write(f"ratelette snapshot: missing {label} env var: {env_name}\n")
    return None


def run_snapshot_from_pricelabs_live(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    missing = []
    if not args.listing:
        missing.append("--listing")
    if not args.pms:
        missing.append("--pms")
    if missing:
        stderr.write(f"ratelette snapshot: {', '.join(missing)} required with --pricelabs-live\n")
        return 2

    api_key_env = (args.pricelabs_api_key_env or "").strip()
    if not api_key_env:
        stderr.write("ratelette snapshot: --pricelabs-api-key-env must name an environment variable\n")
        return 2
    try:
        rotation_roots = recurring_run_roots(
            run_root=args.recurring_run_root,
            archive_root=args.recurring_run_archive_root,
        )
        if rotation_roots is not None:
            run_root, _archive_root = rotation_roots
            output_paths = [
                Path(os.path.abspath(os.fspath(Path(path).expanduser())))
                for path in (args.output_current_prices, args.output_state)
                if path
            ]
            if len(output_paths) != 2 or any(path.parent != run_root for path in output_paths):
                raise OSError("recurring PriceLabs outputs must be direct children of the run root")
    except OSError as exc:
        stderr.write(f"ratelette snapshot: invalid recurring run rotation: {exc}\n")
        return 2
    credential = resolve_pricelabs_snapshot_credential(args, api_key_env, stderr)
    if credential is None:
        return 2

    try:
        client = PriceLabsClient(
            PriceLabsCredentials(credential=credential),
            base_url=args.pricelabs_base_url,
        )
        result = fetch_pricelabs_live_refresh(
            client,
            pms=args.pms,
            listing_id=args.listing,
            property_id=args.property_id,
            observed_at=args.observed_at or datetime.now(timezone.utc).isoformat(),
            default_currency=args.currency,
            evidence_ref=args.evidence_ref or "pricelabs-live-snapshot",
            reason=args.reason,
            include_neighborhood=args.include_neighborhood,
        )
    except (PriceLabsError, ValueError) as exc:
        stderr.write(f"ratelette snapshot: {exc}\n")
        return 2

    if not result.ok:
        stderr.write("ratelette snapshot: PriceLabs snapshot normalization failed\n")
        for error in result.errors:
            stderr.write(f"  row {error.index}: {error.message}\n")
        return 2

    if rotation_roots is not None:
        try:
            prepare_recurring_run_root(*rotation_roots)
        except OSError as exc:
            stderr.write(f"ratelette snapshot: failed to rotate recurring run outputs: {exc}\n")
            return 2

    outputs: dict[str, str | None] = {"current_prices": None, "state": None}
    try:
        current_prices_text = render_current_prices_csv(result.current_prices)
        state_text = json.dumps(result.as_dict(include_snapshot=True), indent=2, sort_keys=True) + "\n"
        if rotation_roots is not None:
            written = write_new_private_text_files([
                (args.output_current_prices, current_prices_text),
                (args.output_state, state_text),
            ])
            outputs["current_prices"], outputs["state"] = map(str, written)
        else:
            if args.output_current_prices:
                outputs["current_prices"] = str(
                    write_text_file(args.output_current_prices, current_prices_text)
                )
            if args.output_state:
                outputs["state"] = str(write_text_file(args.output_state, state_text))
    except OSError as exc:
        stderr.write(f"ratelette snapshot: failed to write output: {exc}\n")
        return 2

    payload = result.as_dict(include_snapshot=False)
    payload["outputs"] = outputs
    write_json(payload, stdout) if args.format == "json" else write_pricelabs_snapshot_text(payload, stdout)
    return 0


def resolve_pricelabs_snapshot_credential(
    args: argparse.Namespace,
    api_key_env: str,
    stderr: TextIO,
) -> str | None:
    credential_value = os.environ.get(api_key_env)
    if credential_value:
        return credential_value

    api_key_file = (getattr(args, "pricelabs_api_key_file", None) or "").strip()
    if api_key_file:
        path = Path(api_key_file).expanduser()
        try:
            credential_value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            stderr.write(f"ratelette snapshot: could not read PriceLabs API key file {path}: {exc}\n")
            return None
        if not credential_value:
            stderr.write(f"ratelette snapshot: PriceLabs API key file is empty: {path}\n")
            return None
        return credential_value

    auth_profile = (getattr(args, "pricelabs_auth_profile", None) or "").strip()
    if not auth_profile:
        stderr.write(f"ratelette snapshot: missing PriceLabs API key env var: {api_key_env}\n")
        return None

    try:
        return resolve_auth_profile_credential(
            auth_profile=auth_profile,
            auth_profiles_path=getattr(args, "pricelabs_auth_profiles_path", DEFAULT_OPENCLAW_AUTH_PROFILES_PATH),
            openclaw_config_path=getattr(args, "openclaw_config_path", DEFAULT_OPENCLAW_CONFIG_PATH),
            expected_provider="pricelabs",
        ).value
    except OpenClawAuthError as exc:
        stderr.write(f"ratelette snapshot: could not resolve PriceLabs auth profile {auth_profile!r}: {exc}\n")
        return None


def run_snapshot_from_airbnb_capture_workflow(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    missing = []
    if not args.listing:
        missing.append("--listing")
    if not args.observed_at:
        missing.append("--observed-at")
    if missing:
        stderr.write(f"ratelette snapshot: {', '.join(missing)} required with --airbnb-capture-workflow\n")
        return 2

    try:
        workflow = build_airbnb_capture_workflow(
            listing_id=args.listing,
            property_id=args.property_id,
            observed_at=args.observed_at,
            dates=args.capture_dates,
            start_date=args.start_date,
            end_date=args.end_date,
            currency=args.currency,
            screenshot_prefix=args.screenshot_prefix,
            evidence_ref=args.evidence_ref or "airbnb-capture-workflow",
        )
    except ValueError as exc:
        stderr.write(f"ratelette snapshot: {exc}\n")
        return 2

    outputs: dict[str, str | None] = {"template": None, "state": None}
    try:
        if args.output_airbnb_template:
            outputs["template"] = str(write_text_file(args.output_airbnb_template, render_airbnb_capture_csv(workflow)))
        if args.output_state:
            outputs["state"] = str(
                write_text_file(
                    args.output_state,
                    json.dumps(workflow.as_dict(), indent=2, sort_keys=True) + "\n",
                )
            )
    except OSError as exc:
        stderr.write(f"ratelette snapshot: failed to write output: {exc}\n")
        return 2

    payload = workflow.as_dict()
    payload["outputs"] = outputs
    write_json(payload, stdout) if args.format == "json" else write_airbnb_capture_workflow_text(payload, stdout)
    return 0


def run_approval_ledger(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    if not args.ledger:
        stderr.write("ratelette approval: --ledger is required\n")
        return 2

    if args.record:
        missing = []
        if not args.plan:
            missing.append("--plan")
        if not args.approver:
            missing.append("--approver")
        if not args.decision:
            missing.append("--decision")
        if missing:
            stderr.write(f"ratelette approval: {', '.join(missing)} required with --record\n")
            return 2
        try:
            entry = approval_entry_from_plan_file(
                args.plan,
                approver=args.approver,
                decision=args.decision,
                decided_at=args.decided_at,
                evidence_refs=args.evidence_refs,
                note=args.note,
            )
            append_approval_entry(args.ledger, entry)
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette approval: {exc}\n")
            return 2
        entries = [entry]
    else:
        try:
            entries = load_approval_entries(args.ledger)
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette approval: {exc}\n")
            return 2

    stdout.write(render_approval_ledger_json(entries) if args.format == "json" else render_approval_ledger_text(entries))
    return 0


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
                bucket_limit=args.bucket_limit,
            )
        except ValueError as exc:
            stderr.write(f"ratelette plan: {exc}\n")
            return 2
        stdout.write(render_plan_review_json(report) if args.format == "json" else render_plan_review_text(report))
        return 0

    stdout.write(render_plan_json(plan) if args.format == "json" else render_plan_text(plan))
    return 0


def run_report_pack(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    missing = []
    if not args.evidence_manifest:
        missing.append("--evidence-manifest")
    if not args.output_dir:
        missing.append("--output-dir")
    if missing:
        stderr.write(f"ratelette pack: {', '.join(missing)} required\n")
        return 2

    try:
        manifest = build_current_state_report_pack(
            args.evidence_manifest,
            args.output_dir,
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
            large_delta_percent=args.large_delta_percent,
            top_limit=args.top_limit,
            bucket_limit=args.bucket_limit,
        )
    except OSError as exc:
        stderr.write(f"ratelette pack: failed to write output: {exc}\n")
        return 2

    stdout.write(render_report_pack_json(manifest) if args.format == "json" else render_report_pack_text(manifest))
    return 0 if manifest.status == STATUS_COMPLETE else 2


def run_approval_export(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    missing = []
    if not args.plan:
        missing.append("--plan")
    if not args.output_dir:
        missing.append("--output-dir")
    if missing:
        stderr.write(f"ratelette export-approval: {', '.join(missing)} required\n")
        return 2

    try:
        package = write_approval_export_package(
            plan_path=args.plan,
            safety_report_path=args.safety_report,
            output_dir=args.output_dir,
            evidence_links=args.evidence_link,
        )
    except (OSError, ValueError) as exc:
        stderr.write(f"ratelette export-approval: {exc}\n")
        return 2

    stdout.write(render_approval_export_json(package) if args.format == "json" else render_approval_export_text(package))
    return 0


def run_daily_workflow(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    if args.operator_scheduler_requests:
        if args.daily_snapshot:
            stderr.write("ratelette workflow: choose only one of --daily-snapshot or --operator-scheduler-requests\n")
            return 2
        missing = []
        for attr, option in [
            ("listing", "--listing"),
            ("property_id", "--property-id"),
            ("work_dir", "--work-dir"),
            ("plan", "--plan"),
            ("output_scheduler_requests", "--output-scheduler-requests"),
        ]:
            if not getattr(args, attr):
                missing.append(option)
        if missing:
            stderr.write(f"ratelette workflow: {', '.join(missing)} required with --operator-scheduler-requests\n")
            return 2
        try:
            result = build_operator_scheduler_request_package(
                listing_id=args.listing,
                property_id=args.property_id,
                plan_path=args.plan,
                work_dir=args.work_dir,
                output_dir=args.output_scheduler_requests,
                run_date=args.run_date,
                observed_at=args.observed_at,
                generated_at=args.observed_at,
                post_write_at=args.post_write_at,
                pms=args.pms,
                pricelabs_api_key_env=args.pricelabs_api_key_env,
                pricelabs_auth_profile=args.pricelabs_auth_profile,
                pricelabs_auth_profiles_path=args.pricelabs_auth_profiles_path,
                openclaw_config_path=args.openclaw_config_path,
                daily_cron=args.daily_cron,
                schedule_timezone=args.schedule_timezone,
            )
            package = write_operator_scheduler_request_package(result)
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette workflow: {exc}\n")
            return 2
        stdout.write(
            render_operator_scheduler_request_json(package)
            if args.format == "json"
            else render_operator_scheduler_request_text(package)
        )
        return 0
    if not args.daily_snapshot:
        stderr.write("ratelette workflow: --daily-snapshot or --operator-scheduler-requests is required\n")
        return 2
    missing = []
    if not args.listing:
        missing.append("--listing")
    if not args.work_dir:
        missing.append("--work-dir")
    if missing:
        stderr.write(f"ratelette workflow: {', '.join(missing)} required\n")
        return 2

    try:
        plan = build_daily_workflow_plan(
            listing_id=args.listing,
            property_id=args.property_id,
            work_dir=args.work_dir,
            run_date=args.run_date,
            observed_at=args.observed_at,
            evidence_manifest=args.evidence_manifest,
            strategy_config=args.strategy_config,
            workflow_manifest=args.output_workflow,
            pms=args.pms,
            pricelabs_api_key_env=args.pricelabs_api_key_env,
            pricelabs_auth_profile=args.pricelabs_auth_profile,
            pricelabs_auth_profiles_path=args.pricelabs_auth_profiles_path,
            openclaw_config_path=args.openclaw_config_path,
            airbnb_window_days=args.airbnb_window_days,
        )
        if args.output_workflow:
            write_daily_workflow(args.output_workflow, plan)
    except (OSError, ValueError) as exc:
        stderr.write(f"ratelette workflow: {exc}\n")
        return 2

    stdout.write(render_daily_workflow_json(plan) if args.format == "json" else render_daily_workflow_text(plan))
    return 0


def run_operator(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    if args.run_scheduler_request:
        missing = []
        if not args.scheduler_request:
            missing.append("--scheduler-request")
        if not args.scheduler_request_sha256:
            missing.append("--scheduler-request-sha256")
        if missing:
            stderr.write(
                "ratelette operator: "
                + " required; ".join(missing)
                + " required with --run-scheduler-request\n"
            )
            return 2
        try:
            payload = execute_scheduler_request_artifact(
                args.scheduler_request,
                expected_execution_sha256=args.scheduler_request_sha256,
            )
        except (OSError, SchedulerExecutionError) as exc:
            stderr.write(f"ratelette operator: scheduler request blocked: {exc}\n")
            return 2
        if args.format == "json":
            write_json(payload, stdout)
        else:
            stdout.write(
                "Ratelette scheduler execution\n"
                f"Status: {payload['status']}\n"
                "Provider writes enabled: no\n"
            )
        return 0
    if args.six_month_review:
        missing = []
        for attr, option in [
            ("listing", "--listing"),
            ("pricelabs_state", "--pricelabs-state"),
            ("nowistay_state", "--nowistay-state"),
            ("ranges", "--ranges"),
            ("output_dir", "--output-dir"),
        ]:
            if not getattr(args, attr):
                missing.append(option)
        if missing:
            stderr.write(f"ratelette operator: {', '.join(missing)} required with --six-month-review\n")
            return 2
        try:
            pricelabs_state = load_pricelabs_state_file(args.pricelabs_state)
            nowistay_state = load_nowistay_state_file(args.nowistay_state)
            local_ranges = load_local_ranges_file(
                args.ranges,
                listing_id=args.listing,
                default_currency=args.currency,
            )
            airbnb_tips = []
            for tips_path in args.airbnb_tips:
                airbnb_tips.extend(load_airbnb_tips_file(tips_path, listing_id=args.listing))
            review = build_six_month_review(
                listing_id=args.listing,
                property_id=args.property_id,
                pms=args.pms,
                pricelabs_state=pricelabs_state,
                nowistay_state=nowistay_state,
                local_ranges=local_ranges,
                airbnb_tips=airbnb_tips,
                start_date=args.start_date,
                end_date=args.end_date,
                months=args.review_months,
                generated_at=args.generated_at,
            )
            package = write_six_month_review_package(args.output_dir, review)
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette operator: {exc}\n")
            return 2
        stdout.write(
            json.dumps(package, indent=2, sort_keys=True) + "\n"
            if args.format == "json"
            else render_six_month_review_text(review)
        )
        return 0

    if args.apply_approved:
        missing = []
        for attr, option in [
            ("plan", "--plan"),
            ("approval_ledger", "--approval-ledger"),
            ("output_dir", "--output-dir"),
            ("pms", "--pms"),
            ("exact_listing", "--exact-listing"),
            ("execution_id", "--execution-id"),
            ("after_snapshot_path", "--after-snapshot-path"),
        ]:
            if not getattr(args, attr):
                missing.append(option)
        if not args.exact_date:
            missing.append("--exact-date")
        if not args.fake_transport:
            missing.append("--fake-transport")
        if missing:
            stderr.write(f"ratelette operator: {', '.join(missing)} required with --apply-approved\n")
            return 2
        try:
            plan_payload = load_plan_payload(args.plan)
            approval_entries = load_approval_entries(args.approval_ledger)
            writer = PriceLabsOverrideWriter(
                PriceLabsCredentials(credential="local-fake-transport"),
                transport=LocalFakePriceLabsTransport(),
                writes_enabled=True,
            local_fake_mode=True,
            )
            result = build_operator_apply_approved_package(
                plan_payload=plan_payload,
                approval_entries=approval_entries,
                writer=writer,
                pms=args.pms,
                exact_listing=args.exact_listing,
                exact_dates=args.exact_date,
                execution_id=args.execution_id,
                after_snapshot_path=args.after_snapshot_path,
                generated_at=args.generated_at,
            )
            package = write_operator_apply_approved_package(args.output_dir, result)
        except (OSError, ValueError, PriceLabsError) as exc:
            stderr.write(f"ratelette operator: {exc}\n")
            return 2
        stdout.write(
            render_operator_apply_approved_json(package)
            if args.format == "json"
            else render_operator_apply_approved_text(package)
        )
        return 0
    if args.check_sync:
        missing = []
        for attr, option in [
            ("plan", "--plan"),
            ("pricelabs_state", "--pricelabs-state"),
            ("nowistay_state", "--nowistay-state"),
            ("output_dir", "--output-dir"),
        ]:
            if not getattr(args, attr):
                missing.append(option)
        if missing:
            stderr.write(f"ratelette operator: {', '.join(missing)} required with --check-sync\n")
            return 2
        try:
            plan_payload = load_plan_payload(args.plan)
            pricelabs_state = load_json_object(args.pricelabs_state, "PriceLabs state")
            nowistay_state = load_json_object(args.nowistay_state, "Nowistay state")
            result = build_operator_check_sync_package(
                plan_payload=plan_payload,
                pricelabs_state=pricelabs_state,
                nowistay_state=nowistay_state,
                generated_at=args.generated_at,
            )
            package = write_operator_check_sync_package(args.output_dir, result)
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette operator: {exc}\n")
            return 2
        stdout.write(
            render_operator_check_sync_json(package)
            if args.format == "json"
            else render_operator_check_sync_text(package)
        )
        return 0
    if not args.prepare:
        stderr.write("ratelette operator: --prepare is required for the current implementation slice\n")
        return 2

    missing = []
    if not args.evidence_manifest:
        missing.append("--evidence-manifest")
    if not args.output_dir:
        missing.append("--output-dir")
    if missing:
        stderr.write(f"ratelette operator: {', '.join(missing)} required with --prepare\n")
        return 2

    try:
        bundle = load_local_evidence_bundle(
            args.evidence_manifest,
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
        )
        result = build_operator_prepare_package(
            bundle,
            reference_date=args.reference_date,
            max_evidence_age_days=args.max_evidence_age_days,
            large_delta_percent=args.large_delta_percent,
            generated_at=args.generated_at,
        )
        package = write_operator_prepare_package(args.output_dir, result)
    except (OSError, EvidenceWorkspaceError, ValueError) as exc:
        stderr.write(f"ratelette operator: {exc}\n")
        return 2

    stdout.write(render_operator_prepare_json(package) if args.format == "json" else render_operator_prepare_text(package))
    return 0


def load_json_object(path: str, label: str) -> dict[str, object]:
    source = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {label} JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} must be a JSON object")
    return payload


def run_apply(args: argparse.Namespace, stdout: TextIO, stderr: TextIO) -> int:
    if args.evidence_report:
        missing = []
        for attr, option in [
            ("plan", "--plan"),
            ("gate_report", "--gate-report"),
            ("before_snapshot", "--before-snapshot"),
            ("after_snapshot", "--after-snapshot"),
            ("output_dir", "--output-dir"),
        ]:
            if not getattr(args, attr):
                missing.append(option)
        if missing:
            stderr.write(f"ratelette apply: {', '.join(missing)} required with --evidence-report\n")
            return 2

        try:
            payload = write_apply_evidence_report(
                plan_path=args.plan,
                gate_report_path=args.gate_report,
                before_snapshot_path=args.before_snapshot,
                after_snapshot_path=args.after_snapshot,
                output_dir=args.output_dir,
                generated_at=args.generated_at,
            )
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette apply: {exc}\n")
            return 2

        stdout.write(
            render_apply_evidence_json(payload)
            if args.format == "json"
            else render_apply_evidence_text(payload)
        )
        return 0 if payload["status"] == STATUS_VERIFIED else 2

    if args.live_gate:
        missing = []
        for attr, option in [
            ("plan", "--plan"),
            ("approval_ledger", "--approval-ledger"),
            ("safety_report", "--safety-report"),
            ("evidence_manifest", "--evidence-manifest"),
            ("nowistay_state", "--nowistay-state"),
            ("pricelabs_state", "--pricelabs-state"),
            ("output_dir", "--output-dir"),
            ("exact_listing", "--exact-listing"),
            ("after_snapshot_path", "--after-snapshot-path"),
        ]:
            if not getattr(args, attr):
                missing.append(option)
        if not args.exact_date:
            missing.append("--exact-date")
        if args.max_evidence_age_days is None:
            missing.append("--max-evidence-age-days")
        if args.provider == "pricelabs" and not args.pms:
            missing.append("--pms")
        if missing:
            stderr.write(f"ratelette apply: {', '.join(missing)} required with --live-gate\n")
            return 2

        try:
            payload = write_live_apply_gate_report(
                plan_path=args.plan,
                approval_ledger_path=args.approval_ledger,
                safety_report_path=args.safety_report,
                evidence_manifest_path=args.evidence_manifest,
                nowistay_state_path=args.nowistay_state,
                pricelabs_state_path=args.pricelabs_state,
                output_dir=args.output_dir,
                provider=args.provider,
                pms=args.pms,
                exact_listing=args.exact_listing,
                exact_dates=args.exact_date,
                after_snapshot_path=args.after_snapshot_path,
                generated_at=args.generated_at,
                reference_date=args.reference_date,
                max_evidence_age_days=args.max_evidence_age_days,
            )
        except (OSError, ValueError) as exc:
            stderr.write(f"ratelette apply: {exc}\n")
            return 2

        stdout.write(
            render_live_apply_gate_json(payload)
            if args.format == "json"
            else render_live_apply_gate_text(payload)
        )
        return 0 if payload["live_apply_ready"] else 2

    if not args.dry_run:
        stderr.write(
            "ratelette apply: write-capable apply is not approved; "
            "use --dry-run, --live-gate, or --evidence-report to generate local evidence artifacts only\n"
        )
        return 2
    missing = []
    if not args.plan:
        missing.append("--plan")
    if not args.output_dir:
        missing.append("--output-dir")
    if missing:
        stderr.write(f"ratelette apply: {', '.join(missing)} required with --dry-run\n")
        return 2

    try:
        payload = write_apply_dry_run(
            plan_path=args.plan,
            output_dir=args.output_dir,
            provider=args.provider,
            generated_at=args.generated_at,
        )
    except (OSError, ValueError) as exc:
        stderr.write(f"ratelette apply: {exc}\n")
        return 2

    stdout.write(render_apply_dry_run_json(payload) if args.format == "json" else render_apply_dry_run_text(payload))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        snapshot_modes = [
            bool(args.nowistay_input),
            bool(args.nowistay_live),
            bool(args.pricelabs_live),
            bool(args.airbnb_capture_workflow),
        ]
        if sum(snapshot_modes) > 1:
            sys.stderr.write(
                "ratelette snapshot: choose only one provider input: --nowistay-input, --nowistay-live, --pricelabs-live, or --airbnb-capture-workflow\n"
            )
            return 2
        if args.nowistay_input:
            return run_snapshot_from_nowistay_input(args, sys.stdout, sys.stderr)
        if args.nowistay_live:
            return run_snapshot_from_nowistay_live(args, sys.stdout, sys.stderr)
        if args.pricelabs_live:
            return run_snapshot_from_pricelabs_live(args, sys.stdout, sys.stderr)
        if args.airbnb_capture_workflow:
            return run_snapshot_from_airbnb_capture_workflow(args, sys.stdout, sys.stderr)
    if args.command == "approval":
        return run_approval_ledger(args, sys.stdout, sys.stderr)
    if args.command == "analyze" and args.evidence_manifest:
        return run_analyze_from_manifest(args, sys.stdout, sys.stderr)
    if args.command == "plan" and args.evidence_manifest:
        return run_plan_from_manifest(args, sys.stdout, sys.stderr)
    if args.command == "pack" and (args.evidence_manifest or args.output_dir):
        return run_report_pack(args, sys.stdout, sys.stderr)
    if args.command == "export-approval" and (args.plan or args.output_dir):
        return run_approval_export(args, sys.stdout, sys.stderr)
    if args.command == "workflow":
        return run_daily_workflow(args, sys.stdout, sys.stderr)
    if args.command == "operator":
        return run_operator(args, sys.stdout, sys.stderr)
    if args.command == "apply":
        return run_apply(args, sys.stdout, sys.stderr)
    result = build_result(args)
    write_result(result, args.format, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
