from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ratelette.approval_ledger import load_plan_payload, plan_hash
from ratelette.connectors.nowistay import mcp_tool_for_operation
from ratelette.openclaw_auth import (
    DEFAULT_OPENCLAW_AUTH_PROFILES_PATH,
    DEFAULT_OPENCLAW_CONFIG_PATH,
    DEFAULT_PRICELABS_AUTH_PROFILE,
)
from ratelette.plans import PLAN_ENVELOPE_SCHEMA
from ratelette.provider_contracts import NOWISTAY_REFRESH_CONTRACT
from ratelette.ranges import parse_date, parse_datetime


OPERATOR_SCHEDULER_REQUESTS_SCHEMA = "ratelette.operator.scheduler_requests/v1"
OPENCLAW_CRON_REQUEST_SCHEMA = "ratelette.openclaw.cron_request/v1"
SCHEDULER_READINESS_SCHEMA = "ratelette.operator.scheduler_readiness/v1"
NOWISTAY_READ_ONLY_EXPORT_CONTRACT_SCHEMA = "ratelette.nowistay.read_only_export_contract/v1"

DEFAULT_DAILY_CRON = "15 9,21 * * *"
DEFAULT_SCHEDULE_TIMEZONE = "Asia/Seoul"
DEFAULT_SESSION_TARGET = "session:ratelette-sync-monitor"
DEFAULT_RATELETTE_SRC = Path(__file__).resolve().parents[1]
DEFAULT_NOWISTAY_READONLY_HELPER = Path(__file__).resolve().parents[2] / "scripts" / "openclaw-nowistay-readonly-call.mjs"
EXECUTABLE_STEP_KINDS = frozenset({"ratelette-command", "openclaw-readonly-tool-contract"})


@dataclass(frozen=True)
class SchedulerRequestPackage:
    payload: dict[str, Any]


def build_operator_scheduler_request_package(
    *,
    listing_id: str,
    plan_path: str | Path,
    work_dir: str | Path,
    output_dir: str | Path,
    property_id: str | None = None,
    pms: str = "channex",
    pricelabs_api_key_env: str = "PRICELABS_API_KEY",
    pricelabs_auth_profile: str | None = DEFAULT_PRICELABS_AUTH_PROFILE,
    pricelabs_auth_profiles_path: str | Path | None = DEFAULT_OPENCLAW_AUTH_PROFILES_PATH,
    openclaw_config_path: str | Path | None = DEFAULT_OPENCLAW_CONFIG_PATH,
    run_date: Any | None = None,
    observed_at: Any | None = None,
    generated_at: Any | None = None,
    post_write_at: Any | None = None,
    daily_cron: str = DEFAULT_DAILY_CRON,
    schedule_timezone: str = DEFAULT_SCHEDULE_TIMEZONE,
) -> SchedulerRequestPackage:
    listing = require_text(listing_id, "listing_id")
    property_ref = require_text(property_id, "property_id")
    parsed_generated_at = parse_datetime(
        generated_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "generated_at",
    )
    parsed_observed_at = parse_datetime(observed_at or parsed_generated_at.isoformat(), "observed_at")
    parsed_run_date = parse_date(run_date or parsed_observed_at.date(), "run_date")
    local_zone = parse_zoneinfo(schedule_timezone)
    parsed_post_write_at = parse_datetime(post_write_at or parsed_generated_at.isoformat(), "post_write_at")

    plan = Path(plan_path).expanduser().resolve()
    plan_summary = load_scheduler_plan_summary(plan, listing_id=listing)
    work_root = Path(work_dir).expanduser().resolve() / parsed_run_date.isoformat()
    request_root = Path(output_dir).expanduser().resolve()
    future_delayed_runs = [
        item for item in delayed_run_times(parsed_post_write_at, local_zone)
        if item[2] > parsed_generated_at
    ]
    outputs = scheduler_output_paths(request_root, delayed_slugs=[slug for slug, _label, _run_at in future_delayed_runs])

    daily_run = build_run_paths(work_root / "daily-sync-monitor", plan)
    daily_request = build_cron_request(
        request_id="daily-monitor",
        kind="daily-monitor",
        name="Ratelette daily sync monitor",
        schedule={"kind": "cron", "expr": require_text(daily_cron, "daily_cron"), "tz": schedule_timezone},
        session_target=DEFAULT_SESSION_TARGET,
        run_paths=daily_run,
        listing_id=listing,
        property_id=property_ref,
        plan_summary=plan_summary,
        pms=pms,
        pricelabs_api_key_env=pricelabs_api_key_env,
        pricelabs_auth_profile=pricelabs_auth_profile,
        pricelabs_auth_profiles_path=pricelabs_auth_profiles_path,
        openclaw_config_path=openclaw_config_path,
        observed_at=parsed_observed_at,
        request_artifact=outputs["daily_monitor_cron_request_json"],
        delete_after_run=False,
    )

    delayed_requests = []
    for slug, label, run_at in future_delayed_runs:
        delayed_run = build_run_paths(work_root / "delayed-sync-checks" / slug, plan)
        delayed_requests.append(
            build_cron_request(
                request_id=f"delayed-{slug}",
                kind="post-write-delayed-check",
                name=f"Ratelette delayed sync check {label}",
                schedule={"kind": "at", "at": run_at.isoformat()},
                session_target="isolated",
                run_paths=delayed_run,
                listing_id=listing,
                property_id=property_ref,
                plan_summary=plan_summary,
                pms=pms,
                pricelabs_api_key_env=pricelabs_api_key_env,
                pricelabs_auth_profile=pricelabs_auth_profile,
                pricelabs_auth_profiles_path=pricelabs_auth_profiles_path,
                openclaw_config_path=openclaw_config_path,
                observed_at=run_at,
                request_artifact=outputs[f"delayed_{slug}_cron_request_json"],
                delete_after_run=True,
            )
        )

    package = {
        "schema_version": OPERATOR_SCHEDULER_REQUESTS_SCHEMA,
        "mode": "scheduler-request-drafts",
        "generated_at": parsed_generated_at.isoformat(),
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "cron_install_enabled": False,
        "cron_jobs_created": 0,
        "installable": False,
        "listing_id": listing,
        "property_id": property_ref,
        "plan": plan_summary,
        "plan_path": str(plan),
        "work_dir": str(work_root),
        "output_dir": str(request_root),
        "schedule_timezone": schedule_timezone,
        "daily_cron": daily_cron,
        "post_write_at": parsed_post_write_at.isoformat(),
        "outputs": outputs,
        "summary": {
            "draft_requests": 1 + len(delayed_requests),
            "daily_monitor_requests": 1,
            "delayed_check_requests": len(delayed_requests),
            "cron_jobs_created": 0,
            "stale_delayed_checks_omitted": len(delayed_run_times(parsed_post_write_at, local_zone)) - len(delayed_requests),
        },
        "requests": {
            "daily_monitor": daily_request,
            "delayed_checks": delayed_requests,
        },
        "safety": safety_contract(),
    }
    readiness = validate_scheduler_readiness(package, now=parsed_generated_at, raise_on_error=True)
    package["readiness"] = readiness
    package["installable"] = readiness["installable"]
    package["status"] = "installable-draft" if readiness["installable"] else "blocked-draft"
    for request in iter_scheduler_requests(package):
        request["installable"] = readiness["installable"]
        request["status"] = package["status"]
    return SchedulerRequestPackage(payload=package)


def write_operator_scheduler_request_package(result: SchedulerRequestPackage) -> dict[str, Any]:
    package = result.payload
    output_root = Path(package["output_dir"])
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = package["outputs"]
    Path(outputs["package_json"]).write_text(render_operator_scheduler_request_json(package), encoding="utf-8")
    Path(outputs["daily_monitor_cron_request_json"]).write_text(
        json.dumps(package["requests"]["daily_monitor"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    for request in package["requests"]["delayed_checks"]:
        request_id = request["id"].replace("delayed-", "delayed_")
        output_key = f"{request_id}_cron_request_json"
        Path(outputs[output_key]).write_text(json.dumps(request, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    Path(outputs["markdown"]).write_text(render_operator_scheduler_request_markdown(package), encoding="utf-8")
    return package


def build_cron_request(
    *,
    request_id: str,
    kind: str,
    name: str,
    schedule: dict[str, Any],
    session_target: str,
    run_paths: dict[str, str],
    listing_id: str,
    property_id: str | None,
    plan_summary: dict[str, Any],
    pms: str,
    pricelabs_api_key_env: str,
    pricelabs_auth_profile: str | None,
    pricelabs_auth_profiles_path: str | Path | None,
    openclaw_config_path: str | Path | None,
    observed_at: datetime,
    request_artifact: str,
    delete_after_run: bool,
) -> dict[str, Any]:
    steps = build_scheduler_steps(
        run_paths=run_paths,
        listing_id=listing_id,
        property_id=property_id,
        plan_summary=plan_summary,
        pms=pms,
        pricelabs_api_key_env=pricelabs_api_key_env,
        pricelabs_auth_profile=pricelabs_auth_profile,
        pricelabs_auth_profiles_path=pricelabs_auth_profiles_path,
        openclaw_config_path=openclaw_config_path,
        observed_at=observed_at,
    )
    job = {
        "name": name,
        "schedule": schedule,
        "sessionTarget": session_target,
        "enabled": True,
        "deleteAfterRun": delete_after_run,
        "payload": {
            "kind": "agentTurn",
            "message": cron_prompt(
                request_id=request_id,
                request_artifact=request_artifact,
                run_paths=run_paths,
            ),
        },
        "delivery": {"mode": "announce", "bestEffort": True},
    }
    return {
        "schema_version": OPENCLAW_CRON_REQUEST_SCHEMA,
        "id": request_id,
        "kind": kind,
        "status": "draft-not-installed",
        "installable": False,
        "install_enabled": False,
        "cron_job_created": False,
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "request_artifact": request_artifact,
        "job": job,
        "steps": steps,
        "expected_outputs": {
            "pricelabs_state": run_paths["pricelabs_state"],
            "nowistay_state": run_paths["nowistay_state"],
            "check_sync_output_dir": run_paths["check_sync_output_dir"],
            "sync_check_summary": str(Path(run_paths["check_sync_output_dir"]) / "sync-check-summary.json"),
        },
        "safety": safety_contract(),
    }


def build_scheduler_steps(
    *,
    run_paths: dict[str, str],
    listing_id: str,
    property_id: str | None,
    plan_summary: dict[str, Any],
    pms: str,
    pricelabs_api_key_env: str,
    pricelabs_auth_profile: str | None,
    pricelabs_auth_profiles_path: str | Path | None,
    openclaw_config_path: str | Path | None,
    observed_at: datetime,
) -> list[dict[str, Any]]:
    pricelabs_command = [
        *ratelette_cli_command_prefix(),
        "snapshot",
        "--listing",
        listing_id,
    ]
    if property_id:
        pricelabs_command.extend(["--property-id", property_id])
    pricelabs_command.extend([
        "--pricelabs-live",
        "--pms",
        pms,
        "--observed-at",
        observed_at.isoformat(),
        "--pricelabs-api-key-env",
        pricelabs_api_key_env,
        "--output-current-prices",
        run_paths["pricelabs_current_prices"],
        "--output-state",
        run_paths["pricelabs_state"],
        "--format",
        "json",
    ])
    auth_profile = optional_text(pricelabs_auth_profile)
    if auth_profile:
        pricelabs_command.extend(["--pricelabs-auth-profile", auth_profile])
        if pricelabs_auth_profiles_path:
            pricelabs_command.extend(["--pricelabs-auth-profiles-path", str(pricelabs_auth_profiles_path)])
        if openclaw_config_path:
            pricelabs_command.extend(["--openclaw-config-path", str(openclaw_config_path)])

    nowistay_normalize_command = [
        *ratelette_cli_command_prefix(),
        "snapshot",
        "--listing",
        listing_id,
    ]
    if property_id:
        nowistay_normalize_command.extend(["--property-id", property_id])
    nowistay_normalize_command.extend([
        "--nowistay-export",
        run_paths["nowistay_export"],
        "--observed-at",
        observed_at.isoformat(),
        "--output-state",
        run_paths["nowistay_state"],
        "--format",
        "json",
    ])

    nowistay_contract = nowistay_read_only_export_contract(
        run_paths=run_paths,
        listing_id=listing_id,
        property_id=property_id,
        plan_summary=plan_summary,
        observed_at=observed_at,
    )
    nowistay_export_command = [
        "node",
        str(DEFAULT_NOWISTAY_READONLY_HELPER),
        "tool",
        "get_calendar_ari",
        json.dumps(nowistay_contract["tool_params"], sort_keys=True),
        run_paths["nowistay_export"],
    ]

    check_sync_command = [
        *ratelette_cli_command_prefix(),
        "operator",
        "--check-sync",
        "--plan",
        run_paths["plan"],
        "--pricelabs-state",
        run_paths["pricelabs_state"],
        "--nowistay-state",
        run_paths["nowistay_state"],
        "--output-dir",
        run_paths["check_sync_output_dir"],
        "--generated-at",
        observed_at.isoformat(),
        "--format",
        "json",
    ]

    return [
        {
            "name": "pricelabs-read-only-snapshot",
            "kind": "ratelette-command",
            "provider_writes_enabled": False,
            "command": pricelabs_command,
            "outputs": [run_paths["pricelabs_current_prices"], run_paths["pricelabs_state"]],
            "note": (
                f"Reads PriceLabs with env var name {pricelabs_api_key_env}"
                + (f" or OpenClaw auth profile {auth_profile}" if auth_profile else "")
                + "; the secret value is not stored here."
            ),
        },
        {
            "name": "nowistay-read-only-export",
            "kind": "openclaw-readonly-tool-contract",
            "provider_writes_enabled": False,
            "contract": nowistay_contract,
            "command": nowistay_export_command,
            "outputs": [run_paths["nowistay_export"]],
            "note": "Cron may satisfy this through the declared Nowistay read-only MCP tool contract or the bundled read-only helper command.",
        },
        {
            "name": "nowistay-normalize-export",
            "kind": "ratelette-command",
            "provider_writes_enabled": False,
            "command": nowistay_normalize_command,
            "outputs": [run_paths["nowistay_state"]],
        },
        {
            "name": "ratelette-check-sync",
            "kind": "ratelette-command",
            "provider_writes_enabled": False,
            "command": check_sync_command,
            "outputs": [run_paths["check_sync_output_dir"]],
        },
    ]


def ratelette_cli_command_prefix() -> list[str]:
    return [
        "env",
        f"PYTHONPATH={DEFAULT_RATELETTE_SRC}",
        sys.executable,
        "-m",
        "ratelette.cli",
    ]


def build_run_paths(run_root: Path, plan_path: Path) -> dict[str, str]:
    return {
        "run_root": str(run_root),
        "plan": str(plan_path),
        "pricelabs_current_prices": str(run_root / "current-prices-pricelabs.csv"),
        "pricelabs_state": str(run_root / "pricelabs-state.json"),
        "nowistay_export": str(run_root / "nowistay-ari-export.json"),
        "nowistay_state": str(run_root / "nowistay-state.json"),
        "check_sync_output_dir": str(run_root / "check-sync"),
    }


def scheduler_output_paths(output_root: Path, *, delayed_slugs: list[str] | None = None) -> dict[str, str]:
    outputs = {
        "package_json": str(output_root / "scheduler-request-package.json"),
        "daily_monitor_cron_request_json": str(output_root / "daily-monitor-cron-request.json"),
        "markdown": str(output_root / "scheduler-requests.md"),
    }
    for slug in delayed_slugs or ["30m", "2h", "next_morning"]:
        outputs[f"delayed_{slug}_cron_request_json"] = str(
            output_root / f"delayed-sync-check-{slug.replace('_', '-')}-cron-request.json"
        )
    return outputs


def delayed_run_times(post_write_at: datetime, local_zone: ZoneInfo) -> list[tuple[str, str, datetime]]:
    local_base = post_write_at.astimezone(local_zone)
    next_morning = datetime.combine(
        local_base.date() + timedelta(days=1),
        time(hour=9),
        tzinfo=local_zone,
    )
    return [
        ("30m", "+30m", post_write_at + timedelta(minutes=30)),
        ("2h", "+2h", post_write_at + timedelta(hours=2)),
        ("next_morning", "next morning", next_morning),
    ]


def cron_prompt(*, request_id: str, request_artifact: str, run_paths: dict[str, str]) -> str:
    return "\n".join(
        [
            f"Run Ratelette scheduler request `{request_id}` from `{request_artifact}`.",
            "Safety boundary: read-only sync checking only. Do not approve prices, do not write PriceLabs, Nowistay, Airbnb, availability, min-stay, restrictions, bookings, or guest messages.",
            "Run the request steps in order. Use only the embedded command arrays, declared OpenClaw read-only tool contracts, and helper commands embedded in the artifact.",
            "Do not substitute a bare `ratelette` executable; generated Ratelette CLI commands use `env PYTHONPATH=... python3 -m ratelette.cli` so isolated cron sessions do not depend on PATH.",
            f"After the check-sync command step, summarize `{Path(run_paths['check_sync_output_dir']) / 'sync-check-summary.json'}` compactly.",
            "If required evidence is unavailable, report the blocker and stop; do not improvise pricing logic in the cron prompt.",
        ]
    )


def safety_contract() -> dict[str, Any]:
    return {
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "cron_install_enabled": False,
        "price_approval_enabled": False,
        "forbidden_actions": [
            "PriceLabs writes",
            "Nowistay writes",
            "Airbnb direct writes",
            "availability changes",
            "min-stay changes",
            "stop-sell changes",
            "CTA/CTD changes",
            "restriction changes",
            "booking changes",
            "guest messaging",
        ],
    }


def render_operator_scheduler_request_json(package: dict[str, Any]) -> str:
    return json.dumps(package, indent=2, sort_keys=True) + "\n"


def render_operator_scheduler_request_text(package: dict[str, Any]) -> str:
    summary = package["summary"]
    return "\n".join(
        [
            "Ratelette operator scheduler requests",
            "Mode: scheduler-request-drafts",
            "Writes enabled: no",
            "Provider writes enabled: no",
            "Cron install enabled: no",
            f"Installable: {'yes' if package.get('installable') else 'no'}",
            f"Draft requests: {summary['draft_requests']}",
            f"Daily monitor requests: {summary['daily_monitor_requests']}",
            f"Delayed check requests: {summary['delayed_check_requests']}",
            f"Stale delayed checks omitted: {summary.get('stale_delayed_checks_omitted', 0)}",
            f"Output dir: {package['output_dir']}",
        ]
    ) + "\n"


def render_operator_scheduler_request_markdown(package: dict[str, Any]) -> str:
    lines = [
        "# Ratelette Scheduler Request Drafts",
        "",
        f"Generated at: `{package['generated_at']}`",
        f"Listing: `{package['listing_id']}`",
        f"Plan: `{package['plan_path']}`",
        "",
        "## Safety",
        "",
        "- Cron install enabled: `false`.",
        f"- Installable after approval: `{'true' if package.get('installable') else 'false'}`.",
        "- Provider writes enabled: `false`.",
        "- Daily unattended write cron: out of scope.",
        "- Cron jobs must call Ratelette CLI artifacts and must not decide prices.",
        "",
        "## Draft Requests",
        "",
    ]
    requests = [package["requests"]["daily_monitor"], *package["requests"]["delayed_checks"]]
    for request in requests:
        job = request["job"]
        lines.extend(
            [
                f"### {job['name']}",
                "",
                f"- Status: `{request['status']}`",
                f"- Session target: `{job['sessionTarget']}`",
                f"- Schedule: `{json.dumps(job['schedule'], sort_keys=True)}`",
                f"- Request file: `{request['request_artifact']}`",
                f"- Check output: `{request['expected_outputs']['check_sync_output_dir']}`",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def load_scheduler_plan_summary(plan_path: Path, *, listing_id: str) -> dict[str, Any]:
    payload = load_plan_payload(plan_path)
    if payload.get("schema_version") != PLAN_ENVELOPE_SCHEMA:
        raise ValueError(
            "operator scheduler requests require a ratelette.plan_envelope/v1 plan; convert legacy/manual plans before scheduling"
        )
    if payload.get("mode") != "review-only":
        raise ValueError("operator scheduler plan must be review-only")
    if payload.get("writes_enabled") is not False:
        raise ValueError("operator scheduler plan must have writes_enabled=false")
    changes = payload.get("changes")
    if not isinstance(changes, list) or not changes:
        raise ValueError("operator scheduler plan must include at least one change")

    targets = []
    dates = []
    listing_ids = set()
    for index, change in enumerate(changes, start=1):
        if not isinstance(change, dict):
            raise ValueError(f"plan change {index} must be an object")
        change_listing = require_text(change.get("listing_id"), f"plan change {index} listing_id")
        stay_date = parse_date(change.get("stay_date"), f"plan change {index} stay_date").isoformat()
        listing_ids.add(change_listing)
        dates.append(stay_date)
        targets.append(
            {
                "listing_id": change_listing,
                "stay_date": stay_date,
                "currency": optional_text(change.get("currency")),
                "after_price": require_text(change.get("after_price"), f"plan change {index} after_price"),
            }
        )
    if listing_ids != {listing_id}:
        raise ValueError(f"operator scheduler plan listing mismatch: expected {listing_id}, found {sorted(listing_ids)}")
    return {
        "schema_version": PLAN_ENVELOPE_SCHEMA,
        "id": require_text(payload.get("id"), "plan id"),
        "hash": plan_hash(payload),
        "mode": payload.get("mode"),
        "writes_enabled": payload.get("writes_enabled"),
        "approval_status": optional_text(payload.get("approval_status")),
        "target_count": len(targets),
        "listing_ids": sorted(listing_ids),
        "date_window": {"start": min(dates), "end": max(dates)},
        "targets": targets,
    }


def nowistay_read_only_export_contract(
    *,
    run_paths: dict[str, str],
    listing_id: str,
    property_id: str | None,
    plan_summary: dict[str, Any],
    observed_at: datetime,
) -> dict[str, Any]:
    property_ref = require_text(property_id, "property_id")
    property_param: str | int = int(property_ref) if property_ref.isdigit() else property_ref
    date_window = plan_summary["date_window"]
    operation = "calendar.get"
    return {
        "schema_version": NOWISTAY_READ_ONLY_EXPORT_CONTRACT_SCHEMA,
        "provider": "nowistay",
        "mode": "read-only",
        "writes_enabled": False,
        "generic_gateway_invocation_allowed": False,
        "listing_id": listing_id,
        "property_id": property_ref,
        "date_window": date_window,
        "observed_at": observed_at.isoformat(),
        "required_operation": operation,
        "required_mcp_tool": mcp_tool_for_operation(operation),
        "allowed_operations": [operation],
        "allowed_mcp_tools": [mcp_tool_for_operation(operation)],
        "tool_params": {
            "property_id": property_param,
            "start_date": date_window["start"],
            "end_date": date_window["end"],
        },
        "output_path": run_paths["nowistay_export"],
        "output_schema_hint": {
            "format": "json",
            "accepted_container_keys": ["calendar", "calendar_ari", "ari", "data", "items", "days", "dates", "rates"],
            "normalizer": "env PYTHONPATH=... python3 -m ratelette.cli snapshot --nowistay-export",
            "normalized_output_path": run_paths["nowistay_state"],
            "normalized_schema": "ratelette.nowistay.current_state/v1",
        },
        "provider_refresh_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(),
        "forbidden_actions": safety_contract()["forbidden_actions"],
    }


def validate_scheduler_readiness(
    package: dict[str, Any],
    *,
    now: str | datetime | None = None,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    parsed_now = parse_datetime(now or datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "now")
    issues: list[dict[str, Any]] = []
    if package.get("schema_version") != OPERATOR_SCHEDULER_REQUESTS_SCHEMA:
        issues.append({"code": "wrong-schema", "message": "scheduler package schema is not recognized"})
    if package.get("provider_writes_enabled") is not False:
        issues.append({"code": "provider-writes-enabled", "message": "provider writes must be disabled"})
    if package.get("cron_jobs_created") not in (0, None):
        issues.append({"code": "cron-already-created", "message": "readiness validator only accepts not-yet-installed drafts"})
    plan = package.get("plan")
    if not isinstance(plan, dict) or plan.get("schema_version") != PLAN_ENVELOPE_SCHEMA:
        issues.append({"code": "non-plan-envelope", "message": "scheduler package must reference a PlanEnvelope summary"})

    for request in iter_scheduler_requests(package):
        request_id = request.get("id") or "unknown"
        schedule = ((request.get("job") or {}).get("schedule") or {})
        if schedule.get("kind") == "at":
            run_at = parse_datetime(schedule.get("at"), f"{request_id} schedule.at")
            if run_at <= parsed_now:
                issues.append(
                    {
                        "code": "stale-one-shot",
                        "request_id": request_id,
                        "message": f"one-shot schedule is not in the future: {run_at.isoformat()}",
                    }
                )
        for step in request.get("steps") or []:
            issues.extend(validate_scheduler_step_readiness(request_id, step))

    report = {
        "schema_version": SCHEDULER_READINESS_SCHEMA,
        "checked_at": parsed_now.isoformat(),
        "installable": not issues,
        "issues": issues,
        "summary": {
            "issues": len(issues),
            "requests_checked": len(iter_scheduler_requests(package)),
        },
    }
    if raise_on_error and issues:
        raise ValueError(
            "scheduler package is not installable: "
            + "; ".join(issue["code"] for issue in issues)
        )
    return report


def validate_scheduler_step_readiness(request_id: str, step: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    name = step.get("name") or "unknown-step"
    kind = step.get("kind")
    if kind == "external-read-only-input":
        issues.append(
            {
                "code": "external-input-placeholder",
                "request_id": request_id,
                "step": name,
                "message": "external-input placeholders are not executable by cron",
            }
        )
    elif kind not in EXECUTABLE_STEP_KINDS:
        issues.append(
            {
                "code": "unknown-step-kind",
                "request_id": request_id,
                "step": name,
                "message": f"step kind is not executable by cron: {kind}",
            }
        )
    if step.get("provider_writes_enabled") is not False:
        issues.append(
            {
                "code": "step-provider-writes-enabled",
                "request_id": request_id,
                "step": name,
                "message": "step provider writes must be disabled",
            }
        )
    if kind == "ratelette-command":
        command = step.get("command")
        if command is None:
            issues.append(
                {
                    "code": "missing-command",
                    "request_id": request_id,
                    "step": name,
                    "message": "ratelette-command step must include a command",
                }
            )
        elif (
            not isinstance(command, list)
            or not command
            or any(not isinstance(part, str) or not part for part in command)
        ):
            issues.append(
                {
                    "code": "invalid-command",
                    "request_id": request_id,
                    "step": name,
                    "message": "ratelette-command step command must be a non-empty list of non-empty strings",
                }
            )
        elif command[0] == "ratelette":
            issues.append(
                {
                    "code": "bare-ratelette-command",
                    "request_id": request_id,
                    "step": name,
                    "message": "cron-safe ratelette commands must not depend on a bare ratelette executable on PATH",
                }
            )
    if kind == "openclaw-readonly-tool-contract":
        contract = step.get("contract")
        if not isinstance(contract, dict):
            issues.append(
                {
                    "code": "missing-readonly-contract",
                    "request_id": request_id,
                    "step": name,
                    "message": "read-only tool-contract step must include a contract",
                }
            )
        else:
            if contract.get("writes_enabled") is not False:
                issues.append(
                    {
                        "code": "contract-writes-enabled",
                        "request_id": request_id,
                        "step": name,
                        "message": "read-only tool contract must have writes_enabled=false",
                    }
                )
            if not contract.get("output_path"):
                issues.append(
                    {
                        "code": "contract-output-missing",
                        "request_id": request_id,
                        "step": name,
                        "message": "read-only tool contract must declare an output path",
                    }
                )
        command = step.get("command")
        if not command:
            issues.append(
                {
                    "code": "missing-readonly-helper-command",
                    "request_id": request_id,
                    "step": name,
                    "message": "read-only tool contract step must include a helper command for isolated cron fallback",
                }
            )
        elif not isinstance(command, list) or len(command) < 2 or not Path(str(command[1])).is_absolute():
            issues.append(
                {
                    "code": "relative-readonly-helper-command",
                    "request_id": request_id,
                    "step": name,
                    "message": "read-only tool contract helper path must be absolute for isolated cron work directories",
                }
            )
    return issues


def iter_scheduler_requests(package: dict[str, Any]) -> list[dict[str, Any]]:
    requests = package.get("requests") if isinstance(package, dict) else None
    if not isinstance(requests, dict):
        return []
    result = []
    daily = requests.get("daily_monitor")
    if isinstance(daily, dict):
        result.append(daily)
    for request in requests.get("delayed_checks") or []:
        if isinstance(request, dict):
            result.append(request)
    return result


def parse_zoneinfo(value: str) -> ZoneInfo:
    try:
        return ZoneInfo(require_text(value, "schedule_timezone"))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown schedule timezone: {value}") from exc


def require_text(value: Any, name: str) -> str:
    text = optional_text(value)
    if text is None:
        raise ValueError(f"{name} is required")
    return text


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
