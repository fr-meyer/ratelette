from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ratelette.approval_ledger import load_plan_payload, plan_hash
from ratelette.ranges import parse_datetime


APPLY_DRY_RUN_SCHEMA = "ratelette.apply_dry_run/v1"
SUPPORTED_DRY_RUN_PROVIDERS = ("provider-neutral", "pricelabs", "nowistay")


def build_apply_dry_run(
    plan_payload: dict[str, Any],
    *,
    provider: str = "provider-neutral",
    generated_at: datetime | str | None = None,
) -> dict[str, Any]:
    provider_name = normalize_provider(provider)
    plan_id = str(plan_payload.get("id") or "").strip()
    if not plan_id:
        raise ValueError("plan id is required")
    if plan_payload.get("writes_enabled") is not False:
        raise ValueError("dry-run apply requires a review-only plan with writes_enabled=false")
    changes = plan_payload.get("changes")
    if not isinstance(changes, list):
        raise ValueError("plan changes must be a list")

    normalized_changes = [normalize_change(change, index) for index, change in enumerate(changes, start=1)]
    plan_digest = plan_hash(plan_payload)
    payload = {
        "schema_version": APPLY_DRY_RUN_SCHEMA,
        "generated_at": normalize_generated_at(generated_at).isoformat(),
        "mode": "dry-run",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "live_apply_approved": False,
        "approval_required_for_live_apply": True,
        "provider": provider_name,
        "plan": {
            "id": plan_id,
            "hash": plan_digest,
            "schema_version": plan_payload.get("schema_version"),
            "mode": plan_payload.get("mode"),
            "approval_status": plan_payload.get("approval_status"),
            "approval_blockers": list(plan_payload.get("approval_blockers") or []),
        },
        "summary": {
            "changes": len(normalized_changes),
            "risk_flags": count_values(flag for change in normalized_changes for flag in change["risk_flags"]),
            "approval_blocked": bool(plan_payload.get("approval_blockers"))
            or plan_payload.get("approval_status") == "approval-blocked",
        },
        "provider_payloads": [
            build_provider_payload(change, provider=provider_name)
            for change in normalized_changes
        ],
        "checklist": build_checklist(normalized_changes, provider=provider_name),
        "outputs": {},
    }
    return payload


def write_apply_dry_run(
    *,
    plan_path: str | Path,
    output_dir: str | Path,
    provider: str = "provider-neutral",
    generated_at: datetime | str | None = None,
) -> dict[str, Any]:
    plan_payload = load_plan_payload(plan_path)
    payload = build_apply_dry_run(plan_payload, provider=provider, generated_at=generated_at)
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "execution_envelope": str(output_root / "execution-envelope.json"),
        "checklist_markdown": str(output_root / "checklist.md"),
    }
    payload["outputs"] = outputs
    Path(outputs["execution_envelope"]).write_text(render_apply_dry_run_json(payload), encoding="utf-8")
    Path(outputs["checklist_markdown"]).write_text(render_apply_dry_run_text(payload), encoding="utf-8")
    return payload


def normalize_provider(provider: str) -> str:
    value = (provider or "provider-neutral").strip()
    if value not in SUPPORTED_DRY_RUN_PROVIDERS:
        allowed = ", ".join(SUPPORTED_DRY_RUN_PROVIDERS)
        raise ValueError(f"unsupported dry-run provider {value!r}; expected one of: {allowed}")
    return value


def normalize_change(change: Any, index: int) -> dict[str, Any]:
    if not isinstance(change, dict):
        raise ValueError(f"plan change {index} must be an object")
    listing_id = str(change.get("listing_id") or "").strip()
    stay_date = str(change.get("stay_date") or "").strip()
    after_price = change.get("after_price")
    currency = str(change.get("currency") or "").strip()
    if not listing_id:
        raise ValueError(f"plan change {index} missing listing_id")
    if not stay_date:
        raise ValueError(f"plan change {index} missing stay_date")
    if after_price is None or str(after_price).strip() == "":
        raise ValueError(f"plan change {index} missing after_price")
    if not currency:
        raise ValueError(f"plan change {index} missing currency")
    return {
        "index": index,
        "listing_id": listing_id,
        "stay_date": stay_date,
        "currency": currency,
        "before_price": change.get("before_price"),
        "after_price": after_price,
        "delta": change.get("delta"),
        "delta_percent": change.get("delta_percent"),
        "reason": change.get("reason"),
        "evidence_ref": change.get("evidence_ref"),
        "risk_flags": [str(flag) for flag in (change.get("risk_flags") or [])],
    }


def build_provider_payload(change: dict[str, Any], *, provider: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "provider_writes_enabled": False,
        "dry_run": True,
        "listing_id": change["listing_id"],
        "stay_date": change["stay_date"],
        "currency": change["currency"],
        "target_price": change["after_price"],
        "reason": change["reason"],
        "evidence_ref": change["evidence_ref"],
        "write_endpoint": None,
        "credential_required": False,
        "operation": "preview-price-override",
    }


def build_checklist(changes: list[dict[str, Any]], *, provider: str) -> list[dict[str, Any]]:
    return [
        {
            "index": change["index"],
            "provider": provider,
            "listing_id": change["listing_id"],
            "stay_date": change["stay_date"],
            "target_price": change["after_price"],
            "currency": change["currency"],
            "provider_write": "not-run",
            "after_snapshot_required_for_live_apply": True,
            "rollback_evidence_required_for_live_apply": True,
        }
        for change in changes
    ]


def render_apply_dry_run_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def render_apply_dry_run_text(payload: dict[str, Any]) -> str:
    lines = [
        "Ratelette apply dry run",
        f"Provider: {payload['provider']}",
        f"Plan: {payload['plan']['id']}",
        f"Plan hash: {payload['plan']['hash']}",
        "Mode: dry-run",
        "Writes enabled: no",
        "Provider writes enabled: no",
        f"Changes: {payload['summary']['changes']}",
        "Checklist:",
    ]
    for item in payload["checklist"]:
        lines.append(
            f"- {item['stay_date']} {item['listing_id']} -> "
            f"{item['target_price']} {item['currency']} ({item['provider_write']})"
        )
    if not payload["checklist"]:
        lines.append("- none")
    lines.extend(
        [
            "",
            "Live apply remains disabled. A write-capable provider adapter requires a separate explicit approval gate.",
        ]
    )
    return "\n".join(lines) + "\n"


def normalize_generated_at(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        return parse_datetime(value, "generated_at")
    return datetime.now(timezone.utc).replace(microsecond=0)


def count_values(values: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        key = str(value).strip() or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))
