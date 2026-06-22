from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ratelette.approval_ledger import load_plan_payload, plan_hash


APPROVAL_EXPORT_SCHEMA = "ratelette.approval_ready_export/v1"

STATUS_APPROVAL_READY = "approval-ready"
STATUS_APPROVAL_BLOCKED = "approval-blocked"


def load_json_object(path: str | Path, *, label: str) -> dict[str, Any]:
    source_path = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"{label} file not found: {source_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {label} JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} JSON must be an object")
    return payload


def load_safety_report_payload(path: str | Path | None) -> dict[str, Any] | None:
    return load_json_object(path, label="safety report") if path else None


def build_approval_export_package(
    plan_payload: dict[str, Any],
    *,
    safety_report: dict[str, Any] | None = None,
    evidence_links: Iterable[str] = (),
    generated_at: datetime | str | None = None,
) -> dict[str, Any]:
    plan_id = str(plan_payload.get("id") or "").strip()
    if not plan_id:
        raise ValueError("plan id is required")
    changes = plan_payload.get("changes")
    if not isinstance(changes, list):
        raise ValueError("plan changes must be a list")

    generated = normalize_generated_at(generated_at)
    normalized_links = [str(link).strip() for link in evidence_links if str(link).strip()]
    approval_status = approval_status_from(plan_payload, safety_report)
    blockers = approval_blockers_from(plan_payload, safety_report)
    diff = build_plan_diff(changes)
    package = {
        "schema_version": APPROVAL_EXPORT_SCHEMA,
        "generated_at": generated.isoformat(),
        "mode": "review-only",
        "writes_enabled": False,
        "status": approval_status,
        "approval_blocked": approval_status == STATUS_APPROVAL_BLOCKED,
        "plan": {
            "id": plan_id,
            "hash": plan_hash(plan_payload),
            "created_at": plan_payload.get("created_at"),
            "approval_status": plan_payload.get("approval_status"),
            "approval_blockers": list(plan_payload.get("approval_blockers") or []),
        },
        "summary": {
            "changes": len(diff),
            "risk_flags": count_values(flag for item in diff for flag in item["risk_flags"]),
            "reasons": count_values(item["reason"] for item in diff),
            "evidence_links": len(normalized_links),
        },
        "diff": diff,
        "evidence_links": normalized_links,
        "safety": safety_summary(safety_report),
        "approval_form": approval_form_stub(plan_id, plan_hash(plan_payload), approval_status, blockers),
        "outputs": {},
    }
    return package


def write_approval_export_package(
    *,
    plan_path: str | Path,
    output_dir: str | Path,
    safety_report_path: str | Path | None = None,
    evidence_links: Iterable[str] = (),
    generated_at: datetime | str | None = None,
) -> dict[str, Any]:
    plan_payload = load_plan_payload(plan_path)
    safety_payload = load_safety_report_payload(safety_report_path)
    package = build_approval_export_package(
        plan_payload,
        safety_report=safety_payload,
        evidence_links=evidence_links,
        generated_at=generated_at,
    )
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "package_json": str(output_root / "package.json"),
        "summary_markdown": str(output_root / "summary.md"),
        "approval_form_markdown": str(output_root / "approval-form.md"),
    }
    package["outputs"] = outputs
    Path(outputs["summary_markdown"]).write_text(render_approval_export_text(package), encoding="utf-8")
    Path(outputs["approval_form_markdown"]).write_text(render_approval_form_markdown(package), encoding="utf-8")
    Path(outputs["package_json"]).write_text(render_approval_export_json(package), encoding="utf-8")
    return package


def approval_status_from(plan_payload: dict[str, Any], safety_report: dict[str, Any] | None) -> str:
    if safety_report and safety_report.get("approval_blocked"):
        return STATUS_APPROVAL_BLOCKED
    if safety_report and safety_report.get("status") == "approval-blocked":
        return STATUS_APPROVAL_BLOCKED
    if plan_payload.get("approval_status") == "approval-blocked":
        return STATUS_APPROVAL_BLOCKED
    if plan_payload.get("approval_blockers"):
        return STATUS_APPROVAL_BLOCKED
    return STATUS_APPROVAL_READY


def approval_blockers_from(plan_payload: dict[str, Any], safety_report: dict[str, Any] | None) -> list[str]:
    blockers = set(str(item) for item in (plan_payload.get("approval_blockers") or []) if str(item).strip())
    if safety_report:
        blockers.update(str(item) for item in (safety_report.get("blocking_codes") or []) if str(item).strip())
    return sorted(blockers)


def safety_summary(safety_report: dict[str, Any] | None) -> dict[str, Any] | None:
    if not safety_report:
        return None
    return {
        "schema_version": safety_report.get("schema_version"),
        "status": safety_report.get("status"),
        "approval_blocked": bool(safety_report.get("approval_blocked")),
        "blocking_codes": list(safety_report.get("blocking_codes") or []),
        "summary": safety_report.get("summary"),
    }


def build_plan_diff(changes: list[Any]) -> list[dict[str, Any]]:
    diff: list[dict[str, Any]] = []
    for index, change in enumerate(changes, start=1):
        if not isinstance(change, dict):
            raise ValueError(f"plan change {index} must be an object")
        risk_flags = [str(flag) for flag in (change.get("risk_flags") or [])]
        diff.append(
            {
                "listing_id": change.get("listing_id"),
                "stay_date": change.get("stay_date"),
                "currency": change.get("currency"),
                "before_price": change.get("before_price"),
                "after_price": change.get("after_price"),
                "delta": change.get("delta"),
                "delta_percent": change.get("delta_percent"),
                "reason": change.get("reason"),
                "evidence_ref": change.get("evidence_ref"),
                "risk_flags": risk_flags,
            }
        )
    return diff


def approval_form_stub(plan_id: str, digest: str, status: str, blockers: list[str]) -> dict[str, Any]:
    return {
        "plan_id": plan_id,
        "plan_hash": digest,
        "status": status,
        "approval_blockers": blockers,
        "decision_options": ["approved", "rejected", "needs-changes"],
        "fields": {
            "approver": "",
            "decision": "",
            "decided_at": "",
            "notes": "",
        },
    }


def render_approval_export_json(package: dict[str, Any]) -> str:
    return json.dumps(package, indent=2, sort_keys=True) + "\n"


def render_approval_export_text(package: dict[str, Any]) -> str:
    lines = [
        "Ratelette approval review package",
        f"Status: {package['status']}",
        "Mode: review-only",
        "Writes enabled: no",
        f"Plan: {package['plan']['id']}",
        f"Plan hash: {package['plan']['hash']}",
        f"Changes: {package['summary']['changes']}",
        "Risk flags:",
    ]
    risk_flags = package["summary"]["risk_flags"]
    lines.extend(f"- {flag}: {count}" for flag, count in sorted(risk_flags.items())) if risk_flags else lines.append("- none")
    blockers = package["approval_form"]["approval_blockers"]
    lines.append("Approval blockers:")
    lines.extend(f"- {blocker}" for blocker in blockers) if blockers else lines.append("- none")
    lines.append("Evidence links:")
    lines.extend(f"- {link}" for link in package["evidence_links"]) if package["evidence_links"] else lines.append("- none")
    return "\n".join(lines) + "\n"


def render_approval_form_markdown(package: dict[str, Any]) -> str:
    form = package["approval_form"]
    blockers = form["approval_blockers"]
    lines = [
        "# Approval Form",
        "",
        f"Plan ID: {form['plan_id']}",
        f"Plan hash: {form['plan_hash']}",
        f"Status: {form['status']}",
        f"Approval blocked: {'yes' if blockers else 'no'}",
        "",
        "Decision:",
        "",
        "- [ ] approved",
        "- [ ] rejected",
        "- [ ] needs-changes",
        "",
        "Approver:",
        "",
        "Decided at:",
        "",
        "Notes:",
        "",
        "Approval blockers:",
    ]
    lines.extend(f"- {blocker}" for blocker in blockers) if blockers else lines.append("- none")
    return "\n".join(lines) + "\n"


def normalize_generated_at(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text)
    return datetime.now(timezone.utc).replace(microsecond=0)


def count_values(values: Iterable[Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        key = str(value).strip() or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))
