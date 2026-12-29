from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ratelette.approval_export import load_json_object, normalize_generated_at
from ratelette.approval_ledger import ApprovalLedgerEntry, load_approval_entries, load_plan_payload, plan_hash
from ratelette.evidence.workspace import load_local_evidence_bundle
from ratelette.ranges import parse_date
from ratelette.provider_preflight import check_provider_preflight
from ratelette.pricelabs_writer import DEFAULT_MAX_WRITE_DATES
from ratelette.trust import build_evidence_trust_report


LIVE_APPLY_GATE_SCHEMA = "ratelette.live_apply_gate/v1"
SUPPORTED_LIVE_GATE_PROVIDERS = ("pricelabs",)

CODE_MISSING_APPROVAL = "missing-approved-ledger-entry"
CODE_PLAN_NOT_REVIEW_ONLY = "plan-not-review-only"
CODE_PLAN_NOT_REVIEWABLE = "plan-not-reviewable"
CODE_SAFETY_PLAN_MISMATCH = "safety-plan-mismatch"
CODE_SAFETY_BLOCKED = "safety-blocked"
CODE_EVIDENCE_NOT_REVIEWABLE = "evidence-not-reviewable"
CODE_SCOPE_LISTING_MISMATCH = "scope-listing-mismatch"
CODE_SCOPE_DATE_MISMATCH = "scope-date-mismatch"
CODE_MISSING_CURRENT_STATE = "missing-current-state-for-scope"
CODE_UNSUPPORTED_PROVIDER = "unsupported-provider"
CODE_MISSING_PMS = "missing-pms"
CODE_MISSING_AFTER_SNAPSHOT = "missing-after-snapshot-path"
CODE_SCOPE_TOO_LARGE = "scope-too-large"
CODE_DUPLICATE_PLAN_SCOPE = "duplicate-plan-scope"
CODE_DUPLICATE_EXACT_DATES = "duplicate-exact-dates"


def write_live_apply_gate_report(
    *,
    plan_path: str | Path,
    approval_ledger_path: str | Path,
    safety_report_path: str | Path,
    evidence_manifest_path: str | Path,
    nowistay_state_path: str | Path,
    pricelabs_state_path: str | Path,
    output_dir: str | Path,
    provider: str,
    pms: str | None,
    exact_listing: str,
    exact_dates: list[str],
    after_snapshot_path: str,
    generated_at: Any | None = None,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
) -> dict[str, Any]:
    plan_payload = load_plan_payload(plan_path)
    approval_entries = load_approval_entries(approval_ledger_path)
    safety_report = load_json_object(safety_report_path, label="safety report")
    bundle = load_local_evidence_bundle(evidence_manifest_path)
    nowistay_state = load_json_object(nowistay_state_path, label="Nowistay state")
    pricelabs_state = load_json_object(pricelabs_state_path, label="PriceLabs state")
    report = build_live_apply_gate_report(
        plan_payload,
        approval_entries=approval_entries,
        safety_report=safety_report,
        evidence_bundle=bundle,
        evidence_manifest_path=evidence_manifest_path,
        nowistay_state=nowistay_state,
        pricelabs_state=pricelabs_state,
        nowistay_state_path=nowistay_state_path,
        pricelabs_state_path=pricelabs_state_path,
        provider=provider,
        pms=pms,
        exact_listing=exact_listing,
        exact_dates=exact_dates,
        after_snapshot_path=after_snapshot_path,
        generated_at=generated_at,
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
    )
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "gate_report_json": str(output_root / "live-gate-report.json"),
        "gate_report_markdown": str(output_root / "live-gate.md"),
    }
    report["outputs"] = outputs
    Path(outputs["gate_report_json"]).write_text(render_live_apply_gate_json(report), encoding="utf-8")
    Path(outputs["gate_report_markdown"]).write_text(render_live_apply_gate_text(report), encoding="utf-8")
    return report


def build_live_apply_gate_report(
    plan_payload: dict[str, Any],
    *,
    approval_entries: list[ApprovalLedgerEntry],
    safety_report: dict[str, Any],
    evidence_bundle: Any,
    evidence_manifest_path: str | Path,
    nowistay_state: dict[str, Any],
    pricelabs_state: dict[str, Any],
    nowistay_state_path: str | Path,
    pricelabs_state_path: str | Path,
    provider: str,
    pms: str | None,
    exact_listing: str,
    exact_dates: list[str],
    after_snapshot_path: str,
    generated_at: Any | None = None,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
) -> dict[str, Any]:
    if max_evidence_age_days is None:
        raise ValueError("max_evidence_age_days is required for live gate freshness checks")
    if max_evidence_age_days < 0:
        raise ValueError("max_evidence_age_days must be non-negative")

    generated = normalize_generated_at(generated_at)
    plan_id = require_text(plan_payload.get("id"), "plan id")
    changes = normalize_plan_changes(plan_payload.get("changes"))
    digest = plan_hash(plan_payload)
    listing = require_text(exact_listing, "exact_listing")
    dates = normalize_exact_dates(exact_dates)
    provider_name = str(provider or "").strip()
    pms_name = str(pms or "").strip()
    after_path = str(after_snapshot_path or "").strip()

    blocking_codes: list[str] = []
    checks: list[dict[str, Any]] = []

    if provider_name not in SUPPORTED_LIVE_GATE_PROVIDERS:
        add_block(checks, blocking_codes, CODE_UNSUPPORTED_PROVIDER, f"unsupported provider {provider_name!r}")
    else:
        add_pass(checks, "provider-supported", f"provider {provider_name}")
    if provider_name == "pricelabs" and not pms_name:
        add_block(checks, blocking_codes, CODE_MISSING_PMS, "PriceLabs PMS identifier is required")
    else:
        add_pass(checks, "provider-scope", f"pms {pms_name or 'not-required'}")
    if not after_path:
        add_block(checks, blocking_codes, CODE_MISSING_AFTER_SNAPSHOT, "after-snapshot path is required")
    else:
        add_pass(checks, "after-snapshot-path", after_path)

    if plan_payload.get("writes_enabled") is not False or plan_payload.get("mode") != "review-only":
        add_block(checks, blocking_codes, CODE_PLAN_NOT_REVIEW_ONLY, "plan must be review-only with writes_enabled=false")
    else:
        add_pass(checks, "plan-mode", "review-only")
    plan_blockers = [str(item) for item in (plan_payload.get("approval_blockers") or []) if str(item).strip()]
    if plan_payload.get("approval_status") == "approval-blocked" or plan_blockers:
        add_block(checks, blocking_codes, CODE_PLAN_NOT_REVIEWABLE, "plan carries approval blockers")
    else:
        add_pass(checks, "plan-approval-status", str(plan_payload.get("approval_status") or "unknown"))

    approved_entry = latest_approved_entry(approval_entries, plan_id=plan_id, digest=digest)
    if approved_entry is None:
        add_block(checks, blocking_codes, CODE_MISSING_APPROVAL, "no approved ledger entry for exact plan hash")
    else:
        add_pass(checks, "approval-ledger", f"approved by {approved_entry.approver}")

    safety_plan_id = str(safety_report.get("plan_id") or "").strip()
    if safety_plan_id != plan_id:
        add_block(checks, blocking_codes, CODE_SAFETY_PLAN_MISMATCH, "safety report plan_id does not match plan")
    safety_codes = [str(item) for item in (safety_report.get("blocking_codes") or []) if str(item).strip()]
    if safety_report.get("approval_blocked") or safety_report.get("status") == "approval-blocked" or safety_codes:
        add_block(checks, blocking_codes, CODE_SAFETY_BLOCKED, "safety report is approval-blocked")
    elif safety_plan_id == plan_id:
        add_pass(checks, "safety-report", "reviewable")

    trust = build_evidence_trust_report(
        evidence_bundle,
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
    )
    if not trust.reviewable:
        add_block(checks, blocking_codes, CODE_EVIDENCE_NOT_REVIEWABLE, ", ".join(trust.issues))
    else:
        add_pass(checks, "evidence-trust", "reviewable")
    if evidence_bundle.manifest.listing_id != listing:
        add_block(checks, blocking_codes, CODE_SCOPE_LISTING_MISMATCH, "evidence listing does not match exact listing")

    plan_scope = scope_from_changes(changes)
    if len(changes) != len(plan_scope):
        add_block(checks, blocking_codes, CODE_DUPLICATE_PLAN_SCOPE, "plan contains duplicate listing/date changes")
    if len(exact_dates) != len(dates):
        add_block(checks, blocking_codes, CODE_DUPLICATE_EXACT_DATES, "exact date allowlist contains duplicates")
    if len(dates) > DEFAULT_MAX_WRITE_DATES:
        add_block(
            checks,
            blocking_codes,
            CODE_SCOPE_TOO_LARGE,
            f"live gate allows at most {DEFAULT_MAX_WRITE_DATES} exact dates per run",
        )
    if set(plan_scope) != {(listing, date) for date in dates}:
        add_block(checks, blocking_codes, CODE_SCOPE_DATE_MISMATCH, "plan changes must match exact listing/date scope")
    else:
        add_pass(checks, "exact-plan-scope", f"{listing} {', '.join(dates)}")

    current_scope = {
        (item.listing_id, item.stay_date.isoformat())
        for item in evidence_bundle.current_prices
    }
    missing_current = sorted({(listing, date) for date in dates} - current_scope)
    if missing_current:
        add_block(
            checks,
            blocking_codes,
            CODE_MISSING_CURRENT_STATE,
            ", ".join(f"{item_listing} {item_date}" for item_listing, item_date in missing_current),
        )
    else:
        add_pass(checks, "current-state-scope", "all exact dates covered")

    provider_preflight = check_provider_preflight(
        nowistay_state=nowistay_state,
        pricelabs_state=pricelabs_state,
        listing_id=listing,
        pms=pms_name,
        exact_dates=dates,
        plan_currencies={change["stay_date"]: str(change.get("currency") or "") for change in changes},
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
    )
    checks.extend(provider_preflight["checks"])
    blocking_codes.extend(provider_preflight["blocking_codes"])
    unique_blockers = sorted(set(blocking_codes))
    return {
        "schema_version": LIVE_APPLY_GATE_SCHEMA,
        "generated_at": generated.isoformat(),
        "mode": "live-gate",
        "live_apply_ready": not unique_blockers,
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "provider": provider_name,
        "pms": pms_name or None,
        "blocking_codes": unique_blockers,
        "plan": {
            "id": plan_id,
            "hash": digest,
            "schema_version": plan_payload.get("schema_version"),
            "mode": plan_payload.get("mode"),
            "writes_enabled": plan_payload.get("writes_enabled"),
            "approval_status": plan_payload.get("approval_status"),
            "approval_blockers": plan_blockers,
            "changes": len(changes),
        },
        "approval": approval_summary(approved_entry),
        "safety": {
            "schema_version": safety_report.get("schema_version"),
            "plan_id": safety_report.get("plan_id"),
            "status": safety_report.get("status"),
            "approval_blocked": bool(safety_report.get("approval_blocked")),
            "blocking_codes": safety_codes,
        },
        "provider_preflight": {
            **provider_preflight,
            "nowistay_state_path": str(Path(nowistay_state_path).expanduser()),
            "pricelabs_state_path": str(Path(pricelabs_state_path).expanduser()),
        },
        "current_state": {
            "evidence_manifest": str(Path(evidence_manifest_path).expanduser()),
            "reviewable": trust.reviewable,
            "status": trust.status,
            "issues": trust.issues,
            "reference_date": trust.reference_date.isoformat(),
            "max_evidence_age_days": max_evidence_age_days,
            "counts": trust.counts,
            "observed_at": trust.observed_at,
        },
        "scope": {
            "listing_id": listing,
            "dates": dates,
        },
        "after_snapshot": {
            "required": True,
            "path": after_path,
        },
        "checks": checks,
        "outputs": {},
    }


def normalize_plan_changes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("plan changes must be a list")
    changes = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"plan change {index} must be an object")
        listing_id = require_text(item.get("listing_id"), f"plan change {index} listing_id")
        stay_date = parse_date(require_text(item.get("stay_date"), f"plan change {index} stay_date"), "stay_date")
        changes.append({**item, "listing_id": listing_id, "stay_date": stay_date.isoformat()})
    if not changes:
        raise ValueError("plan must include at least one change")
    return changes


def normalize_exact_dates(values: list[str]) -> list[str]:
    dates = [parse_date(value, "exact_dates").isoformat() for value in values if str(value).strip()]
    if not dates:
        raise ValueError("at least one exact date is required")
    return sorted(set(dates))


def scope_from_changes(changes: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(change["listing_id"], change["stay_date"]) for change in changes}


def latest_approved_entry(
    entries: list[ApprovalLedgerEntry],
    *,
    plan_id: str,
    digest: str,
) -> ApprovalLedgerEntry | None:
    matches = [
        entry
        for entry in entries
        if entry.plan_id == plan_id and entry.plan_hash == digest and entry.decision == "approved"
    ]
    return max(matches, key=lambda entry: entry.decided_at) if matches else None


def approval_summary(entry: ApprovalLedgerEntry | None) -> dict[str, Any]:
    if entry is None:
        return {
            "approved": False,
            "entry": None,
        }
    payload = entry.as_dict()
    return {
        "approved": True,
        "entry": {
            "plan_id": payload["plan_id"],
            "plan_hash": payload["plan_hash"],
            "approver": payload["approver"],
            "decision": payload["decision"],
            "decided_at": payload["decided_at"],
            "evidence_refs": payload["evidence_refs"],
        },
    }


def add_pass(checks: list[dict[str, Any]], code: str, message: str) -> None:
    checks.append({"code": code, "status": "passed", "message": message})


def add_block(checks: list[dict[str, Any]], blocking_codes: list[str], code: str, message: str) -> None:
    blocking_codes.append(code)
    checks.append({"code": code, "status": "blocked", "message": message})


def require_text(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} is required")
    return text


def render_live_apply_gate_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def render_live_apply_gate_text(report: dict[str, Any]) -> str:
    lines = [
        "Ratelette live apply gate",
        f"Status: {'ready' if report['live_apply_ready'] else 'blocked'}",
        "Mode: live-gate",
        "Writes enabled: no",
        "Provider writes enabled: no",
        f"Provider: {report['provider']}",
        f"Plan: {report['plan']['id']}",
        f"Plan hash: {report['plan']['hash']}",
        f"Scope: {report['scope']['listing_id']} {', '.join(report['scope']['dates'])}",
        f"After-snapshot path: {report['after_snapshot']['path']}",
        "Blocking codes:",
    ]
    lines.extend(f"- {code}" for code in report["blocking_codes"]) if report["blocking_codes"] else lines.append("- none")
    lines.append("Checks:")
    lines.extend(f"- {item['status']} {item['code']}: {item['message']}" for item in report["checks"])
    lines.extend(
        [
            "",
            "This gate report is evidence only. It does not call provider write transport or approve a production run.",
        ]
    )
    return "\n".join(lines) + "\n"
