from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from ratelette.approval_export import load_json_object, normalize_generated_at
from ratelette.approval_ledger import load_plan_payload, plan_hash
from ratelette.ranges import parse_date, parse_money


APPLY_EVIDENCE_SCHEMA = "ratelette.apply_evidence/v1"

STATUS_VERIFIED = "verified"
STATUS_UNRESOLVED = "unresolved"

CELL_VERIFIED = "verified"
CELL_MISMATCHED = "mismatched"
CELL_MISSING_BEFORE = "missing-before"
CELL_MISSING_AFTER = "missing-after"

CODE_GATE_NOT_READY = "gate-not-ready"
CODE_GATE_PLAN_HASH_MISMATCH = "gate-plan-hash-mismatch"
CODE_AFTER_SNAPSHOT_PATH_MISMATCH = "after-snapshot-path-mismatch"

DATE_KEYS = ("stay_date", "date", "day")
PRICE_KEYS = ("price", "rate", "amount", "target_price", "after_price")
CURRENCY_KEYS = ("currency", "currency_code")


@dataclass(frozen=True)
class StatePrice:
    listing_id: str
    stay_date: str
    price: Decimal
    currency: str
    source: str | None
    evidence_ref: str | None
    observed_at: str | None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "listing_id": self.listing_id,
            "stay_date": self.stay_date,
            "price": str(self.price),
            "currency": self.currency,
            "source": self.source,
            "evidence_ref": self.evidence_ref,
            "observed_at": self.observed_at,
            "reason": self.reason,
        }


def write_apply_evidence_report(
    *,
    plan_path: str | Path,
    gate_report_path: str | Path,
    before_snapshot_path: str | Path,
    after_snapshot_path: str | Path,
    output_dir: str | Path,
    generated_at: Any | None = None,
) -> dict[str, Any]:
    plan_payload = load_plan_payload(plan_path)
    gate_report = load_json_object(gate_report_path, label="live gate report")
    before_snapshot = load_json_object(before_snapshot_path, label="before snapshot")
    after_snapshot = load_json_object(after_snapshot_path, label="after snapshot")
    report = build_apply_evidence_report(
        plan_payload,
        gate_report=gate_report,
        before_snapshot=before_snapshot,
        after_snapshot=after_snapshot,
        before_snapshot_path=before_snapshot_path,
        after_snapshot_path=after_snapshot_path,
        generated_at=generated_at,
    )
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "evidence_report_json": str(output_root / "apply-evidence-report.json"),
        "rollback_markdown": str(output_root / "rollback-instructions.md"),
    }
    report["outputs"] = outputs
    Path(outputs["evidence_report_json"]).write_text(render_apply_evidence_json(report), encoding="utf-8")
    Path(outputs["rollback_markdown"]).write_text(render_rollback_markdown(report), encoding="utf-8")
    return report


def build_apply_evidence_report(
    plan_payload: dict[str, Any],
    *,
    gate_report: dict[str, Any],
    before_snapshot: dict[str, Any],
    after_snapshot: dict[str, Any],
    before_snapshot_path: str | Path,
    after_snapshot_path: str | Path,
    generated_at: Any | None = None,
) -> dict[str, Any]:
    generated = normalize_generated_at(generated_at)
    plan_id = require_text(plan_payload.get("id"), "plan id")
    digest = plan_hash(plan_payload)
    changes = normalize_plan_changes(plan_payload.get("changes"))
    gate_plan = gate_report.get("plan") if isinstance(gate_report.get("plan"), dict) else {}
    gate_scope = gate_report.get("scope") if isinstance(gate_report.get("scope"), dict) else {}
    gate_after = gate_report.get("after_snapshot") if isinstance(gate_report.get("after_snapshot"), dict) else {}

    blocking_codes: list[str] = []
    if gate_report.get("live_apply_ready") is not True:
        blocking_codes.append(CODE_GATE_NOT_READY)
    if gate_plan.get("hash") != digest or gate_plan.get("id") != plan_id:
        blocking_codes.append(CODE_GATE_PLAN_HASH_MISMATCH)
    declared_after_path = str(gate_after.get("path") or "").strip()
    supplied_after_path = str(Path(after_snapshot_path).expanduser())
    if declared_after_path and declared_after_path != supplied_after_path:
        blocking_codes.append(CODE_AFTER_SNAPSHOT_PATH_MISMATCH)

    before_index = index_state_prices(extract_state_prices(before_snapshot))
    after_index = index_state_prices(extract_state_prices(after_snapshot))
    cells = [
        compare_change(
            change,
            before=before_index.get((change["listing_id"], change["stay_date"])),
            after=after_index.get((change["listing_id"], change["stay_date"])),
        )
        for change in changes
    ]
    counts = count_statuses(cells)
    unresolved = sum(counts.get(status, 0) for status in (CELL_MISMATCHED, CELL_MISSING_BEFORE, CELL_MISSING_AFTER))
    status = STATUS_VERIFIED if not blocking_codes and unresolved == 0 else STATUS_UNRESOLVED
    rollback = build_rollback(cells)
    return {
        "schema_version": APPLY_EVIDENCE_SCHEMA,
        "generated_at": generated.isoformat(),
        "mode": "after-snapshot-evidence",
        "status": status,
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "provider": gate_report.get("provider"),
        "pms": gate_report.get("pms"),
        "blocking_codes": sorted(set(blocking_codes)),
        "plan": {
            "id": plan_id,
            "hash": digest,
            "changes": len(changes),
        },
        "gate": {
            "live_apply_ready": bool(gate_report.get("live_apply_ready")),
            "blocking_codes": list(gate_report.get("blocking_codes") or []),
            "scope": gate_scope,
        },
        "snapshots": {
            "before": {
                "path": str(Path(before_snapshot_path).expanduser()),
                "schema_version": before_snapshot.get("schema_version"),
                "items": len(before_index),
            },
            "after": {
                "path": supplied_after_path,
                "declared_gate_path": declared_after_path or None,
                "schema_version": after_snapshot.get("schema_version"),
                "items": len(after_index),
            },
        },
        "summary": {
            "cells": len(cells),
            "counts": counts,
            "unresolved": unresolved + len(set(blocking_codes)),
        },
        "cells": cells,
        "rollback": rollback,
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
        after_price = parse_money(item.get("after_price"), f"plan change {index} after_price")
        currency = require_text(item.get("currency"), f"plan change {index} currency").upper()
        changes.append(
            {
                "listing_id": listing_id,
                "stay_date": stay_date.isoformat(),
                "currency": currency,
                "before_price": item.get("before_price"),
                "after_price": after_price,
                "reason": item.get("reason"),
                "evidence_ref": item.get("evidence_ref"),
            }
        )
    if not changes:
        raise ValueError("plan must include at least one change")
    return changes


def extract_state_prices(payload: dict[str, Any]) -> list[StatePrice]:
    listing_fallback = str(payload.get("listing_id") or "").strip()
    rows = payload.get("items")
    if not isinstance(rows, list):
        rows = payload.get("current_prices")
    if not isinstance(rows, list):
        rows = []
    prices: list[StatePrice] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        try:
            prices.append(state_price_from_mapping(row, listing_fallback=listing_fallback, index=index))
        except ValueError:
            continue
    return prices


def state_price_from_mapping(row: dict[str, Any], *, listing_fallback: str, index: int) -> StatePrice:
    listing_id = str(row.get("listing_id") or row.get("id") or listing_fallback).strip()
    if not listing_id:
        raise ValueError(f"state row {index} missing listing_id")
    date_value = first_present(row, DATE_KEYS)
    price_value = first_present(row, PRICE_KEYS)
    currency = str(first_present(row, CURRENCY_KEYS) or row.get("currency") or "").strip().upper()
    if not currency:
        raise ValueError(f"state row {index} missing currency")
    return StatePrice(
        listing_id=listing_id,
        stay_date=parse_date(date_value, "stay_date").isoformat(),
        price=parse_money(price_value, "price"),
        currency=currency,
        source=optional_text(row.get("source")),
        evidence_ref=optional_text(row.get("evidence_ref")),
        observed_at=optional_text(row.get("observed_at")),
        reason=optional_text(row.get("reason")),
    )


def index_state_prices(items: list[StatePrice]) -> dict[tuple[str, str], StatePrice]:
    return {
        (item.listing_id, item.stay_date): item
        for item in items
    }


def compare_change(change: dict[str, Any], *, before: StatePrice | None, after: StatePrice | None) -> dict[str, Any]:
    expected = change["after_price"]
    if after is None:
        status = CELL_MISSING_AFTER
    elif before is None:
        status = CELL_MISSING_BEFORE
    elif after.price != expected or after.currency != change["currency"]:
        status = CELL_MISMATCHED
    else:
        status = CELL_VERIFIED
    return {
        "listing_id": change["listing_id"],
        "stay_date": change["stay_date"],
        "currency": change["currency"],
        "expected_after_price": str(expected),
        "status": status,
        "before": before.as_dict() if before else None,
        "after": after.as_dict() if after else None,
        "reason": change.get("reason"),
        "evidence_ref": change.get("evidence_ref"),
        "price_changed": bool(before and after and before.price != after.price),
    }


def build_rollback(cells: list[dict[str, Any]]) -> dict[str, Any]:
    instructions = []
    for cell in cells:
        before = cell.get("before")
        if before:
            instructions.append(
                {
                    "listing_id": cell["listing_id"],
                    "stay_date": cell["stay_date"],
                    "operation": "manual-restore-price",
                    "target_price": before["price"],
                    "currency": before["currency"],
                    "source_evidence_ref": before.get("evidence_ref"),
                    "note": "If rollback is approved, manually restore this previous price in the provider UI/API.",
                }
            )
        else:
            instructions.append(
                {
                    "listing_id": cell["listing_id"],
                    "stay_date": cell["stay_date"],
                    "operation": "manual-review-required",
                    "target_price": None,
                    "currency": cell["currency"],
                    "source_evidence_ref": None,
                    "note": "No previous-state evidence exists; inspect provider history before any rollback.",
                }
            )
    return {
        "automated": False,
        "requires_explicit_approval": True,
        "instructions": instructions,
    }


def count_statuses(cells: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for cell in cells:
        status = str(cell["status"])
        counts[status] = counts.get(status, 0) + 1
    return dict(sorted(counts.items()))


def first_present(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return None


def require_text(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} is required")
    return text


def optional_text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def render_apply_evidence_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def render_apply_evidence_text(report: dict[str, Any]) -> str:
    lines = [
        "Ratelette apply evidence report",
        f"Status: {report['status']}",
        "Mode: after-snapshot-evidence",
        "Writes enabled: no",
        "Provider writes enabled: no",
        f"Plan: {report['plan']['id']}",
        f"Plan hash: {report['plan']['hash']}",
        f"Cells: {report['summary']['cells']}",
        "Counts:",
    ]
    lines.extend(f"- {key}: {value}" for key, value in report["summary"]["counts"].items())
    if report["blocking_codes"]:
        lines.append("Blocking codes:")
        lines.extend(f"- {code}" for code in report["blocking_codes"])
    lines.append("Cells:")
    for cell in report["cells"]:
        lines.append(
            f"- {cell['status']} {cell['stay_date']} {cell['listing_id']} "
            f"expected {cell['expected_after_price']} {cell['currency']}"
        )
    return "\n".join(lines) + "\n"


def render_rollback_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Rollback Instructions",
        "",
        f"Plan ID: {report['plan']['id']}",
        f"Plan hash: {report['plan']['hash']}",
        "Automated rollback: no",
        "Requires explicit approval: yes",
        "",
        "Instructions:",
    ]
    for item in report["rollback"]["instructions"]:
        lines.extend(
            [
                "",
                f"- Listing: {item['listing_id']}",
                f"  Date: {item['stay_date']}",
                f"  Operation: {item['operation']}",
                f"  Target price: {item['target_price'] or 'manual review'} {item['currency']}",
                f"  Evidence: {item['source_evidence_ref'] or 'none'}",
                f"  Note: {item['note']}",
            ]
        )
    return "\n".join(lines) + "\n"
