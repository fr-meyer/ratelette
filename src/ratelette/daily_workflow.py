from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ratelette.openclaw_auth import (
    DEFAULT_OPENCLAW_AUTH_PROFILES_PATH,
    DEFAULT_OPENCLAW_CONFIG_PATH,
    DEFAULT_PRICELABS_AUTH_PROFILE,
)
from ratelette.ranges import parse_date, parse_datetime


DAILY_WORKFLOW_SCHEMA = "ratelette.daily_workflow/v1"


@dataclass(frozen=True)
class DailyWorkflowStep:
    name: str
    command: list[str]
    provider_writes_enabled: bool
    output_paths: list[str]
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DailyWorkflowPlan:
    run_date: date
    observed_at: datetime
    listing_id: str
    property_id: str | None
    work_dir: Path
    evidence_manifest: Path
    strategy_config: Path | None
    outputs: dict[str, str]
    steps: list[DailyWorkflowStep]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": DAILY_WORKFLOW_SCHEMA,
            "mode": "read-only",
            "writes_enabled": False,
            "run_date": self.run_date.isoformat(),
            "observed_at": self.observed_at.isoformat(),
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "work_dir": str(self.work_dir),
            "evidence_manifest": str(self.evidence_manifest),
            "strategy_config": str(self.strategy_config) if self.strategy_config else None,
            "outputs": self.outputs,
            "steps": [step.as_dict() for step in self.steps],
        }


def build_daily_workflow_plan(
    *,
    listing_id: str,
    work_dir: str | Path,
    run_date: Any | None = None,
    observed_at: Any | None = None,
    property_id: str | None = None,
    evidence_manifest: str | Path | None = None,
    strategy_config: str | Path | None = None,
    workflow_manifest: str | Path | None = None,
    pms: str = "channex",
    pricelabs_api_key_env: str = "PRICELABS_API_KEY",
    pricelabs_auth_profile: str | None = DEFAULT_PRICELABS_AUTH_PROFILE,
    pricelabs_auth_profiles_path: str | Path | None = DEFAULT_OPENCLAW_AUTH_PROFILES_PATH,
    openclaw_config_path: str | Path | None = DEFAULT_OPENCLAW_CONFIG_PATH,
    airbnb_window_days: int = 30,
) -> DailyWorkflowPlan:
    listing = require_text(listing_id, "listing_id")
    parsed_run_date = parse_date(run_date or datetime.now(timezone.utc).date(), "run_date")
    parsed_observed_at = parse_datetime(
        observed_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "observed_at",
    )
    if airbnb_window_days < 0:
        raise ValueError("airbnb_window_days must be non-negative")

    root = Path(work_dir).expanduser().resolve() / parsed_run_date.isoformat()
    manifest_path = (
        Path(evidence_manifest).expanduser().resolve()
        if evidence_manifest
        else root / "evidence-manifest.json"
    )
    strategy_path = Path(strategy_config).expanduser().resolve() if strategy_config else None
    workflow_manifest_path = (
        Path(workflow_manifest).expanduser().resolve()
        if workflow_manifest
        else root / "daily-workflow.json"
    )
    outputs = {
        "pricelabs_current_prices": str(root / "current-prices-pricelabs.csv"),
        "pricelabs_state": str(root / "pricelabs-state.json"),
        "airbnb_template": str(root / "airbnb-price-tips.csv"),
        "airbnb_capture_state": str(root / "airbnb-capture-workflow.json"),
        "generated_ranges": str(root / "generated-ranges.json"),
        "strategy_ranges": str(root / "strategy-ranges.json"),
        "report_pack": str(root / "reports"),
        "workflow_manifest": str(workflow_manifest_path),
    }
    steps = [
        build_pricelabs_step(
            listing_id=listing,
            property_id=property_id,
            observed_at=parsed_observed_at,
            pms=pms,
            pricelabs_api_key_env=pricelabs_api_key_env,
            pricelabs_auth_profile=pricelabs_auth_profile,
            pricelabs_auth_profiles_path=pricelabs_auth_profiles_path,
            openclaw_config_path=openclaw_config_path,
            outputs=outputs,
        ),
        build_airbnb_capture_step(
            listing_id=listing,
            property_id=property_id,
            observed_at=parsed_observed_at,
            run_date=parsed_run_date,
            window_days=airbnb_window_days,
            outputs=outputs,
        ),
        DailyWorkflowStep(
            name="generated-ranges",
            command=[
                "ratelette",
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "generated-ranges",
                "--format",
                "json",
            ],
            provider_writes_enabled=False,
            output_paths=[outputs["generated_ranges"]],
            note="Redirect stdout to the generated_ranges path if desired.",
        ),
        DailyWorkflowStep(
            name="strategy-ranges",
            command=[
                "ratelette",
                "analyze",
                "--evidence-manifest",
                str(manifest_path),
                "--report",
                "strategy-ranges",
                "--strategy-config",
                str(strategy_path or root / "strategy.json"),
                "--format",
                "json",
            ],
            provider_writes_enabled=False,
            output_paths=[outputs["strategy_ranges"]],
            note="Uses private strategy config; redirect stdout to the strategy_ranges path if desired.",
        ),
        DailyWorkflowStep(
            name="current-state-report-pack",
            command=[
                "ratelette",
                "pack",
                "--evidence-manifest",
                str(manifest_path),
                "--output-dir",
                outputs["report_pack"],
                "--format",
                "json",
            ],
            provider_writes_enabled=False,
            output_paths=[outputs["report_pack"]],
        ),
    ]
    return DailyWorkflowPlan(
        run_date=parsed_run_date,
        observed_at=parsed_observed_at,
        listing_id=listing,
        property_id=optional_text(property_id),
        work_dir=root,
        evidence_manifest=manifest_path,
        strategy_config=strategy_path,
        outputs=outputs,
        steps=steps,
    )


def build_pricelabs_step(
    *,
    listing_id: str,
    property_id: str | None,
    observed_at: datetime,
    pms: str,
    pricelabs_api_key_env: str,
    pricelabs_auth_profile: str | None,
    pricelabs_auth_profiles_path: str | Path | None,
    openclaw_config_path: str | Path | None,
    outputs: dict[str, str],
) -> DailyWorkflowStep:
    command = [
        "ratelette",
        "snapshot",
        "--listing",
        listing_id,
        "--pricelabs-live",
        "--pms",
        pms,
        "--observed-at",
        observed_at.isoformat(),
        "--pricelabs-api-key-env",
        pricelabs_api_key_env,
        "--output-current-prices",
        outputs["pricelabs_current_prices"],
        "--output-state",
        outputs["pricelabs_state"],
        "--format",
        "json",
    ]
    if property_id:
        command[4:4] = ["--property-id", property_id]
    auth_profile = optional_text(pricelabs_auth_profile)
    if auth_profile:
        command.extend(["--pricelabs-auth-profile", auth_profile])
        if pricelabs_auth_profiles_path:
            command.extend(["--pricelabs-auth-profiles-path", str(pricelabs_auth_profiles_path)])
        if openclaw_config_path:
            command.extend(["--openclaw-config-path", str(openclaw_config_path)])
    return DailyWorkflowStep(
        name="pricelabs-read-only-snapshot",
        command=command,
        provider_writes_enabled=False,
        output_paths=[outputs["pricelabs_current_prices"], outputs["pricelabs_state"]],
        note=(
            f"Reads PriceLabs from env var {pricelabs_api_key_env}"
            + (f" or OpenClaw auth profile {auth_profile}" if auth_profile else "")
            + "; never store the secret value in files."
        ),
    )


def build_airbnb_capture_step(
    *,
    listing_id: str,
    property_id: str | None,
    observed_at: datetime,
    run_date: date,
    window_days: int,
    outputs: dict[str, str],
) -> DailyWorkflowStep:
    end_date = run_date + timedelta(days=window_days)
    command = [
        "ratelette",
        "snapshot",
        "--airbnb-capture-workflow",
        "--listing",
        listing_id,
        "--observed-at",
        observed_at.isoformat(),
        "--start-date",
        run_date.isoformat(),
        "--end-date",
        end_date.isoformat(),
        "--output-airbnb-template",
        outputs["airbnb_template"],
        "--output-state",
        outputs["airbnb_capture_state"],
        "--format",
        "json",
    ]
    if property_id:
        command[5:5] = ["--property-id", property_id]
    return DailyWorkflowStep(
        name="airbnb-read-only-capture-template",
        command=command,
        provider_writes_enabled=False,
        output_paths=[outputs["airbnb_template"], outputs["airbnb_capture_state"]],
        note="Creates a template only; no Airbnb login, OCR, scraping, messaging, or writes.",
    )


def render_daily_workflow_json(plan: DailyWorkflowPlan) -> str:
    return json.dumps(plan.as_dict(), indent=2, sort_keys=True) + "\n"


def render_daily_workflow_text(plan: DailyWorkflowPlan) -> str:
    lines = [
        "Ratelette daily workflow",
        "Mode: read-only",
        "Writes enabled: no",
        f"Run date: {plan.run_date.isoformat()}",
        f"Listing: {plan.listing_id}",
        f"Work dir: {plan.work_dir}",
        f"Steps: {len(plan.steps)}",
    ]
    for step in plan.steps:
        lines.append(f"- {step.name}: {' '.join(step.command)}")
    return "\n".join(lines) + "\n"


def write_daily_workflow(path: str | Path, plan: DailyWorkflowPlan) -> Path:
    output_path = Path(path).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_daily_workflow_json(plan), encoding="utf-8")
    return output_path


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
