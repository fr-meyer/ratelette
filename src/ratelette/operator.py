from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Iterable

from ratelette.airbnb_reconciliation import (
    FLAG_ABOVE_MAX,
    FLAG_BELOW_FLOOR,
    FLAG_MISSING_RANGE,
    FLAG_MISSING_TIP,
    STATUS_CANDIDATE_TARGET,
    AirbnbReconciliationReport,
    reconcile_airbnb_tips,
)
from ratelette.approval_export import build_approval_export_package, render_approval_export_json
from ratelette.approval_ledger import ApprovalLedgerEntry, plan_hash
from ratelette.booking_history import STATUS_BLOCKED as BOOKING_STATUS_BLOCKED
from ratelette.booking_history import STATUS_BOOKED, BookingHistoryRecord
from ratelette.comparison import (
    FLAG_STALE_EVIDENCE,
    PriceComparisonReport,
    compare_prices,
)
from ratelette.evidence.airbnb import AirbnbPriceTipEvidence, serialize_evidence
from ratelette.evidence.workspace import LocalEvidenceBundle
from ratelette.plans import (
    PlanEnvelope,
    ProposedPriceTarget,
    build_plan_envelope,
    render_plan_json,
)
from ratelette.pricelabs_writer import (
    DEFAULT_MAX_WRITE_DATES,
    PriceLabsLiveWriteGate,
    PriceLabsOverrideWriter,
    batch_from_plan_changes,
)
from ratelette.ranges import parse_date, parse_datetime, parse_money
from ratelette.trust import EvidenceTrustReport, build_evidence_trust_report


OPERATOR_PREPARE_SCHEMA = "ratelette.operator.prepare/v1"
OPERATOR_APPLY_APPROVED_SCHEMA = "ratelette.operator.apply_approved/v1"
OPERATOR_CHECK_SYNC_SCHEMA = "ratelette.operator.check_sync/v1"

STATUS_READY = "approval-ready"
STATUS_READY_WITH_HELD = "approval-ready-with-held-dates"
STATUS_PACKAGE_BLOCKED = "blocked"
STATUS_NO_CHANGES = "no-changes"

BLOCKER_BOOKED_OR_BLOCKED = "booked-or-blocked"
BLOCKER_DUPLICATE_AMBIGUOUS = "duplicate-date-ambiguous"
BLOCKER_GLOBAL_TRUST = "global-trust-not-reviewable"
BLOCKER_MISSING_CURRENT = "missing-current-price"
BLOCKER_MISSING_RANGE = "missing-range"
BLOCKER_MISSING_SCREENSHOT = "missing-screenshot-ref"
BLOCKER_MISSING_TIP = "missing-tip"
BLOCKER_STALE_EVIDENCE = "stale-evidence"

WARNING_ABOVE_MAX = FLAG_ABOVE_MAX
WARNING_BELOW_FLOOR = FLAG_BELOW_FLOOR
WARNING_LARGE_DELTA = "large-delta"

SYNC_STATUS_SYNCED = "synced"
SYNC_STATUS_PENDING = "pending"
SYNC_STATUS_MISMATCH = "mismatch"
SYNC_STATUS_MISSING = "missing"
SYNC_STATUS_UNAVAILABLE = "unavailable"

SYNC_CHECK_MATCH = "match"
SYNC_CHECK_MISMATCH = "mismatch"
SYNC_CHECK_MISSING = "missing"

STATE_DATE_KEYS = ("stay_date", "date", "day")
STATE_PRICE_KEYS = ("price", "rate", "amount", "final_price", "listing_price")
STATE_CURRENCY_KEYS = ("currency", "currency_code")
STATE_ROW_CONTAINER_KEYS = ("listing_prices", "prices", "calendar", "calendar_ari", "ari", "data", "items", "days", "dates")
OVERRIDE_ROW_CONTAINER_KEYS = ("overrides", "data", "items", "rows", "dates")


@dataclass(frozen=True)
class OperatorPrepareResult:
    package: dict[str, Any]
    plan: PlanEnvelope
    approval_package: dict[str, Any]


@dataclass(frozen=True)
class OperatorApplyApprovedResult:
    package: dict[str, Any]


@dataclass(frozen=True)
class OperatorCheckSyncResult:
    package: dict[str, Any]


class LocalFakePriceLabsTransport:
    """Deterministic local transport for apply-approved orchestration tests."""

    ratelette_local_fake = True

    def __init__(self, *, fail_on_chunk: int | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_on_chunk = fail_on_chunk

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int, Any]:
        self.calls.append(
            {
                "method": method,
                "path": path,
                "body": body,
                "headers": {key: "[redacted]" if key.lower() == "x-api-key" else value for key, value in headers.items()},
                "timeout": timeout,
            }
        )
        chunk_number = len(self.calls)
        if self.fail_on_chunk == chunk_number:
            return 500, {"ok": False, "error": "fake transport failure"}
        return 200, {
            "ok": True,
            "transport": "local-fake",
            "chunk": chunk_number,
            "dates": [item.get("date") for item in body.get("overrides", [])],
        }


def build_operator_prepare_package(
    bundle: LocalEvidenceBundle,
    *,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
    large_delta_percent: Decimal | str = Decimal("0.20"),
    generated_at: datetime | str | None = None,
) -> OperatorPrepareResult:
    generated = normalize_generated_at(generated_at)
    trust = build_evidence_trust_report(
        bundle,
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
    )
    comparison = bundle.compare_prices(
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
    )
    deduped = dedupe_airbnb_tips(bundle.airbnb_tips)
    selected_tips = [item["evidence"] for item in deduped["selected"]]
    airbnb = reconcile_airbnb_tips(
        selected_tips,
        bundle.ranges,
        listing_id=bundle.manifest.listing_id,
    )

    normalized_rows, proposals = build_prepare_rows(
        bundle=bundle,
        comparison=comparison,
        airbnb=airbnb,
        duplicate_blockers=deduped["ambiguous"],
        trust=trust,
        large_delta_percent=large_delta_percent,
    )
    plan = build_plan_envelope(
        comparison,
        proposals,
        trusted_current_state=True,
        created_at=generated,
        large_delta_percent=large_delta_percent,
    )
    plan_payload = plan.as_dict()
    digest = plan_hash(plan_payload)
    approval_package = build_approval_export_package(
        plan_payload,
        evidence_links=evidence_links_for_package(bundle),
        generated_at=generated,
    )
    summary = build_summary(normalized_rows, trust=trust, plan=plan)
    status = status_from_summary(summary)
    package = {
        "schema_version": OPERATOR_PREPARE_SCHEMA,
        "generated_at": generated.isoformat(),
        "mode": "prepare",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "status": status,
        "listing_id": bundle.manifest.listing_id,
        "property_id": bundle.manifest.property_id,
        "contracts": operator_contracts(),
        "summary": summary,
        "trust": trust.as_dict(),
        "normalized_tip_rows": normalized_rows,
        "warning_blocker_report": warning_blocker_report(normalized_rows, trust=trust),
        "plan": {
            "id": plan.id,
            "hash": digest,
            "changes": len(plan.changes),
            "writes_enabled": plan.writes_enabled,
        },
        "approval_package": approval_package_without_diff(approval_package),
        "outputs": {},
    }
    return OperatorPrepareResult(package=package, plan=plan, approval_package=approval_package)


def build_operator_apply_approved_package(
    *,
    plan_payload: dict[str, Any],
    approval_entries: list[ApprovalLedgerEntry],
    writer: PriceLabsOverrideWriter,
    pms: str,
    exact_listing: str,
    exact_dates: list[str],
    execution_id: str,
    after_snapshot_path: str,
    generated_at: datetime | str | None = None,
    max_dates_per_chunk: int = DEFAULT_MAX_WRITE_DATES,
) -> OperatorApplyApprovedResult:
    generated = normalize_generated_at(generated_at)
    normalized = normalize_apply_inputs(
        plan_payload=plan_payload,
        approval_entries=approval_entries,
        pms=pms,
        exact_listing=exact_listing,
        exact_dates=exact_dates,
        execution_id=execution_id,
        after_snapshot_path=after_snapshot_path,
        max_dates_per_chunk=max_dates_per_chunk,
    )
    plan_id = normalized["plan_id"]
    digest = normalized["plan_hash"]
    approved_entry = normalized["approval_entry"]
    changes = normalized["changes"]
    chunks = []
    attempted = written = verified = failed = 0
    for chunk_index, chunk_changes in enumerate(chunked(changes, max_dates_per_chunk), start=1):
        attempted += len(chunk_changes)
        chunk_execution_id = f"{execution_id}-chunk-{chunk_index:02d}"
        gate = PriceLabsLiveWriteGate(
            live_write_approved=True,
            approved_by=approved_entry.approver,
            approval_reference=f"approval-ledger:{approved_entry.plan_hash}",
            approved_at=approved_entry.decided_at,
            plan_id=plan_id,
            plan_hash=digest,
            execution_id=chunk_execution_id,
            after_snapshot_path=after_snapshot_path,
            exact_dates=[change["stay_date"] for change in chunk_changes],
        )
        batch = batch_from_plan_changes(
            listing_id=exact_listing,
            pms=pms,
            changes=writer_changes_for_fixed_airbnb_tips(chunk_changes),
            reason_prefix=f"Ratelette approved plan {plan_id}",
        )
        result = writer.add_or_update_overrides(batch, gate=gate)
        chunk_verification = verify_fake_fixed_override_chunk(result.request_body, result.status_code)
        chunk_written = len(chunk_changes) if 200 <= result.status_code < 300 else 0
        chunk_verified = sum(1 for row in chunk_verification["rows"] if row["status"] == "stored-override-verified")
        written += chunk_written
        verified += chunk_verified
        failed += len(chunk_changes) - chunk_verified
        chunks.append(
            {
                "index": chunk_index,
                "execution_id": chunk_execution_id,
                "dates": [change["stay_date"] for change in chunk_changes],
                "status_code": result.status_code,
                "write_status": "written" if 200 <= result.status_code < 300 else "failed",
                "path": result.path,
                "request_body": result.request_body,
                "response": result.response,
                "readback_verification": chunk_verification,
            }
        )

    package = {
        "schema_version": OPERATOR_APPLY_APPROVED_SCHEMA,
        "generated_at": generated.isoformat(),
        "mode": "apply-approved-local-fake",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "live_provider_call": False,
        "transport": "local-fake",
        "provider": "pricelabs",
        "pms": pms,
        "listing_id": exact_listing,
        "plan": {
            "id": plan_id,
            "hash": digest,
            "changes": len(changes),
            "exact_dates": [change["stay_date"] for change in changes],
        },
        "approval": {
            "approver": approved_entry.approver,
            "decision": approved_entry.decision,
            "decided_at": approved_entry.decided_at.isoformat(),
            "reference": f"approval-ledger:{approved_entry.plan_hash}",
        },
        "summary": {
            "approved_dates": len(changes),
            "chunks": len(chunks),
            "attempted": attempted,
            "written": written,
            "verified": verified,
            "failed": failed,
            "held": 0,
            "max_dates_per_chunk": max_dates_per_chunk,
        },
        "chunks": chunks,
        "outputs": {},
    }
    return OperatorApplyApprovedResult(package=package)


def build_operator_check_sync_package(
    *,
    plan_payload: dict[str, Any],
    pricelabs_state: dict[str, Any],
    nowistay_state: dict[str, Any],
    generated_at: datetime | str | None = None,
) -> OperatorCheckSyncResult:
    generated = normalize_generated_at(generated_at)
    normalized = normalize_sync_inputs(
        plan_payload=plan_payload,
        pricelabs_state=pricelabs_state,
        nowistay_state=nowistay_state,
    )
    plan_id = normalized["plan_id"]
    digest = normalized["plan_hash"]
    targets = normalized["targets"]
    pricelabs_effective = index_provider_prices(pricelabs_state)
    pricelabs_overrides = index_pricelabs_overrides(pricelabs_state)
    nowistay_ari = index_provider_prices(nowistay_state)

    rows = []
    for target in targets:
        key = (target["listing_id"], target["stay_date"])
        effective = provider_match_row(pricelabs_effective.get(key), target)
        override = pricelabs_override_match_row(pricelabs_overrides.get(key), target)
        nowistay = provider_match_row(nowistay_ari.get(key), target, include_availability=True)
        status = sync_status_from_checks(override, effective, nowistay)
        rows.append(
            {
                "listing_id": target["listing_id"],
                "stay_date": target["stay_date"],
                "target_price": target["target_price"],
                "currency": target["currency"],
                "status": status,
                "pricelabs_override": override,
                "pricelabs_effective": effective,
                "nowistay_ari": nowistay,
            }
        )

    package = {
        "schema_version": OPERATOR_CHECK_SYNC_SCHEMA,
        "generated_at": generated.isoformat(),
        "mode": "check-sync",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "live_provider_call": False,
        "plan": {
            "id": plan_id,
            "hash": digest,
            "changes": len(targets),
            "target_dates": [target["stay_date"] for target in targets],
        },
        "inputs": {
            "pricelabs_state": state_input_summary(pricelabs_state),
            "nowistay_state": state_input_summary(nowistay_state),
        },
        "summary": build_sync_summary(rows),
        "rows": rows,
        "pricelabs_effective": provider_section(
            "ratelette.operator.check_sync.pricelabs_effective/v1",
            rows,
            "pricelabs_effective",
        ),
        "pricelabs_overrides": provider_section(
            "ratelette.operator.check_sync.pricelabs_overrides/v1",
            rows,
            "pricelabs_override",
        ),
        "nowistay_ari": provider_section(
            "ratelette.operator.check_sync.nowistay_ari/v1",
            rows,
            "nowistay_ari",
        ),
        "outputs": {},
    }
    return OperatorCheckSyncResult(package=package)


def write_operator_prepare_package(
    output_dir: str | Path,
    result: OperatorPrepareResult,
) -> dict[str, Any]:
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "summary_json": str(output_root / "summary.json"),
        "normalized_tips_json": str(output_root / "normalized-tip-rows.json"),
        "warning_blocker_report_json": str(output_root / "warning-blocker-report.json"),
        "plan_json": str(output_root / "plan.json"),
        "plan_hash": str(output_root / "plan.sha256"),
        "approval_package_json": str(output_root / "approval-package.json"),
        "approval_request_markdown": str(output_root / "approval-request.md"),
    }
    package = {**result.package, "outputs": outputs}
    plan_payload = result.plan.as_dict()
    digest = plan_hash(plan_payload)
    Path(outputs["summary_json"]).write_text(render_operator_prepare_json(package), encoding="utf-8")
    Path(outputs["normalized_tips_json"]).write_text(
        json.dumps(package["normalized_tip_rows"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    Path(outputs["warning_blocker_report_json"]).write_text(
        json.dumps(package["warning_blocker_report"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    Path(outputs["plan_json"]).write_text(render_plan_json(result.plan), encoding="utf-8")
    Path(outputs["plan_hash"]).write_text(digest + "\n", encoding="utf-8")
    Path(outputs["approval_package_json"]).write_text(
        render_approval_export_json(result.approval_package),
        encoding="utf-8",
    )
    Path(outputs["approval_request_markdown"]).write_text(
        render_approval_request_markdown(package, plan_payload),
        encoding="utf-8",
    )
    return package


def write_operator_apply_approved_package(
    output_dir: str | Path,
    result: OperatorApplyApprovedResult,
) -> dict[str, Any]:
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "execution_summary_json": str(output_root / "execution-summary.json"),
        "target_readback_csv": str(output_root / "post-write-target-readback.csv"),
    }
    chunk_outputs = []
    for chunk in result.package["chunks"]:
        chunk_index = chunk["index"]
        write_result_path = output_root / f"chunk-{chunk_index:02d}-write-result.json"
        readback_path = output_root / f"chunk-{chunk_index:02d}-readback-verification.json"
        write_result_path.write_text(
            json.dumps(
                {
                    "schema_version": "ratelette.operator.apply_approved.chunk_write_result/v1",
                    "writes_enabled": False,
                    "provider_writes_enabled": False,
                    "transport": "local-fake",
                    **chunk,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        readback_path.write_text(
            json.dumps(chunk["readback_verification"], indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        chunk_outputs.append(
            {
                "chunk": chunk_index,
                "write_result_json": str(write_result_path),
                "readback_verification_json": str(readback_path),
            }
        )
    package = {**result.package, "outputs": {**outputs, "chunks": chunk_outputs}}
    Path(outputs["execution_summary_json"]).write_text(render_operator_apply_approved_json(package), encoding="utf-8")
    Path(outputs["target_readback_csv"]).write_text(render_target_readback_csv(package), encoding="utf-8")
    return package


def write_operator_check_sync_package(
    output_dir: str | Path,
    result: OperatorCheckSyncResult,
) -> dict[str, Any]:
    output_root = Path(output_dir).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    outputs = {
        "sync_check_summary_json": str(output_root / "sync-check-summary.json"),
        "target_sync_check_csv": str(output_root / "target-sync-check.csv"),
        "target_pricelabs_effective_check_json": str(output_root / "target-pricelabs-effective-check.json"),
        "target_pricelabs_overrides_check_json": str(output_root / "target-pricelabs-overrides-check.json"),
        "target_nowistay_ari_check_json": str(output_root / "target-nowistay-ari-check.json"),
    }
    package = {**result.package, "outputs": outputs}
    Path(outputs["sync_check_summary_json"]).write_text(render_operator_check_sync_json(package), encoding="utf-8")
    Path(outputs["target_sync_check_csv"]).write_text(render_target_sync_check_csv(package), encoding="utf-8")
    Path(outputs["target_pricelabs_effective_check_json"]).write_text(
        json.dumps(package["pricelabs_effective"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    Path(outputs["target_pricelabs_overrides_check_json"]).write_text(
        json.dumps(package["pricelabs_overrides"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    Path(outputs["target_nowistay_ari_check_json"]).write_text(
        json.dumps(package["nowistay_ari"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return package


def dedupe_airbnb_tips(evidence: Iterable[AirbnbPriceTipEvidence]) -> dict[str, list[Any]]:
    by_date: dict[str, list[AirbnbPriceTipEvidence]] = {}
    for item in evidence:
        by_date.setdefault(parse_date(item.date, "date").isoformat(), []).append(item)

    selected = []
    ambiguous = []
    for stay_date, group in sorted(by_date.items()):
        if len(group) == 1:
            selected.append({"date": stay_date, "evidence": group[0], "dedupe_status": "single"})
            continue
        ordered = sorted(group, key=tip_sort_key, reverse=True)
        newest = ordered[0]
        tied = [item for item in ordered if tip_sort_key(item) == tip_sort_key(newest)]
        tied_fingerprints = {tip_fingerprint(item) for item in tied}
        if len(tied) > 1 and len(tied_fingerprints) > 1:
            ambiguous.append(
                {
                    "date": stay_date,
                    "blocker": BLOCKER_DUPLICATE_AMBIGUOUS,
                    "candidates": [tip_payload(item) for item in tied],
                }
            )
            continue
        selected.append({"date": stay_date, "evidence": newest, "dedupe_status": "latest"})
    return {"selected": selected, "ambiguous": ambiguous}


def build_prepare_rows(
    *,
    bundle: LocalEvidenceBundle,
    comparison: PriceComparisonReport,
    airbnb: AirbnbReconciliationReport,
    duplicate_blockers: list[dict[str, Any]],
    trust: EvidenceTrustReport,
    large_delta_percent: Decimal | str,
) -> tuple[list[dict[str, Any]], list[ProposedPriceTarget]]:
    comparison_index = {
        (item.current.listing_id, item.current.stay_date): item
        for item in comparison.items
    }
    booking_index = booking_status_by_date(bundle.booking_history)
    duplicate_index = {item["date"]: item for item in duplicate_blockers}
    threshold = Decimal(str(large_delta_percent))
    rows: list[dict[str, Any]] = []
    proposals: list[ProposedPriceTarget] = []

    for decision in airbnb.decisions:
        stay_date = parse_date(decision.date, "date")
        key = (decision.listing_id, stay_date)
        comparison_item = comparison_index.get(key)
        current_price = comparison_item.current.price if comparison_item else None
        warnings = warning_flags_for_decision(decision.flags)
        blockers = blocker_flags_for_decision(decision.flags)

        if not trust.reviewable:
            blockers.append(BLOCKER_GLOBAL_TRUST)
        if decision.date in duplicate_index:
            blockers.append(BLOCKER_DUPLICATE_AMBIGUOUS)
        if not decision.evidence.screenshot_ref:
            blockers.append(BLOCKER_MISSING_SCREENSHOT)
        if comparison_item is None:
            blockers.append(BLOCKER_MISSING_CURRENT)
        elif FLAG_STALE_EVIDENCE in comparison_item.flags:
            blockers.append(BLOCKER_STALE_EVIDENCE)
        if booking_index.get(key) in {STATUS_BOOKED, BOOKING_STATUS_BLOCKED}:
            blockers.append(BLOCKER_BOOKED_OR_BLOCKED)

        needs_change = (
            decision.status == STATUS_CANDIDATE_TARGET
            and decision.candidate_target is not None
            and current_price is not None
            and current_price != decision.candidate_target
        )
        if current_price is not None and decision.candidate_target is not None:
            if is_large_delta(current_price, decision.candidate_target, threshold):
                warnings.append(WARNING_LARGE_DELTA)
        approvable = needs_change and not blockers
        if approvable:
            evidence_ref = decision.evidence.screenshot_ref or f"airbnb-tip:{decision.date}"
            proposals.append(
                ProposedPriceTarget(
                    listing_id=decision.listing_id,
                    stay_date=stay_date,
                    target_price=decision.candidate_target,
                    reason="airbnb-tip-objective",
                    evidence_ref=evidence_ref,
                )
            )
        rows.append(
            {
                "listing_id": decision.listing_id,
                "stay_date": decision.date,
                "status": row_status(
                    needs_change=needs_change,
                    approvable=approvable,
                    blockers=blockers,
                ),
                "needs_change": needs_change,
                "approvable": approvable,
                "current_price": str(current_price) if current_price is not None else None,
                "target_price": str(decision.candidate_target) if decision.candidate_target is not None else None,
                "currency": decision.currency or (comparison_item.current.currency if comparison_item else None),
                "warnings": sorted(set(warnings)),
                "blockers": sorted(set(blockers)),
                "evidence": tip_payload(decision.evidence),
            }
        )

    for duplicate in duplicate_blockers:
        if any(row["stay_date"] == duplicate["date"] for row in rows):
            continue
        rows.append(
            {
                "listing_id": bundle.manifest.listing_id,
                "stay_date": duplicate["date"],
                "status": "held",
                "needs_change": False,
                "approvable": False,
                "current_price": None,
                "target_price": None,
                "currency": None,
                "warnings": [],
                "blockers": [BLOCKER_DUPLICATE_AMBIGUOUS],
                "evidence": {"duplicates": duplicate["candidates"]},
            }
        )

    return sorted(rows, key=lambda item: (item["stay_date"], item["listing_id"])), proposals


def warning_flags_for_decision(flags: Iterable[str]) -> list[str]:
    warnings = []
    for flag in flags:
        if flag in {FLAG_BELOW_FLOOR, FLAG_ABOVE_MAX}:
            warnings.append(flag)
    return warnings


def blocker_flags_for_decision(flags: Iterable[str]) -> list[str]:
    blockers = []
    for flag in flags:
        if flag == FLAG_MISSING_RANGE:
            blockers.append(BLOCKER_MISSING_RANGE)
        if flag == FLAG_MISSING_TIP:
            blockers.append(BLOCKER_MISSING_TIP)
    return blockers


def booking_status_by_date(records: Iterable[BookingHistoryRecord]) -> dict[tuple[str, Any], str]:
    index = {}
    for record in records:
        if record.occupancy_status in {STATUS_BOOKED, BOOKING_STATUS_BLOCKED}:
            index[(record.listing_id, record.stay_date)] = record.occupancy_status
    return index


def is_large_delta(before_price: Decimal, after_price: Decimal, threshold: Decimal) -> bool:
    if before_price <= 0:
        return True
    return abs(after_price - before_price) / before_price >= threshold


def row_status(*, needs_change: bool, approvable: bool, blockers: list[str]) -> str:
    if blockers:
        return "held"
    if approvable:
        return "ready"
    if not needs_change:
        return "already-matching"
    return "needs-review"


def build_summary(
    rows: list[dict[str, Any]],
    *,
    trust: EvidenceTrustReport,
    plan: PlanEnvelope,
) -> dict[str, Any]:
    return {
        "tips": len(rows),
        "ready": sum(1 for row in rows if row["status"] == "ready"),
        "held": sum(1 for row in rows if row["status"] == "held"),
        "already_matching": sum(1 for row in rows if row["status"] == "already-matching"),
        "plan_changes": len(plan.changes),
        "warnings": count_values(flag for row in rows for flag in row["warnings"]),
        "blockers": count_values(flag for row in rows for flag in row["blockers"]),
        "trust_status": trust.status,
        "trust_issues": trust.issues,
    }


def status_from_summary(summary: dict[str, Any]) -> str:
    if summary["plan_changes"] and summary["held"]:
        return STATUS_READY_WITH_HELD
    if summary["plan_changes"]:
        return STATUS_READY
    if summary["held"]:
        return STATUS_PACKAGE_BLOCKED
    return STATUS_NO_CHANGES


def warning_blocker_report(rows: list[dict[str, Any]], *, trust: EvidenceTrustReport) -> dict[str, Any]:
    return {
        "schema_version": "ratelette.operator.warning_blocker_report/v1",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "summary": {
            "warnings": count_values(flag for row in rows for flag in row["warnings"]),
            "blockers": count_values(flag for row in rows for flag in row["blockers"]),
            "trust_status": trust.status,
            "trust_issues": trust.issues,
        },
        "rows": [
            {
                "listing_id": row["listing_id"],
                "stay_date": row["stay_date"],
                "status": row["status"],
                "warnings": row["warnings"],
                "blockers": row["blockers"],
            }
            for row in rows
        ],
    }


def normalize_sync_inputs(
    *,
    plan_payload: dict[str, Any],
    pricelabs_state: dict[str, Any],
    nowistay_state: dict[str, Any],
) -> dict[str, Any]:
    if plan_payload.get("writes_enabled") is not False or plan_payload.get("mode") != "review-only":
        raise ValueError("check-sync requires a review-only plan with writes_enabled=false")
    plan_id = str(plan_payload.get("id") or "").strip()
    if not plan_id:
        raise ValueError("plan id is required")
    changes = normalize_apply_changes(plan_payload.get("changes"))
    if not changes:
        raise ValueError("check-sync requires at least one plan change")
    if not isinstance(pricelabs_state, dict):
        raise ValueError("PriceLabs state must be a JSON object")
    if not isinstance(nowistay_state, dict):
        raise ValueError("Nowistay state must be a JSON object")
    targets = [
        {
            "listing_id": change["listing_id"],
            "stay_date": change["stay_date"],
            "currency": change["currency"],
            "target_price": str(parse_money(change["after_price"], "after_price")),
        }
        for change in changes
    ]
    scope = {(target["listing_id"], target["stay_date"]) for target in targets}
    if len(scope) != len(targets):
        raise ValueError("duplicate listing/date targets are not allowed")
    return {
        "plan_id": plan_id,
        "plan_hash": plan_hash(plan_payload),
        "targets": sorted(targets, key=lambda item: (item["stay_date"], item["listing_id"])),
    }


def index_provider_prices(state: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    default_listing = provider_state_listing_id(state)
    index: dict[tuple[str, str], dict[str, Any]] = {}
    for row in iter_state_rows(state.get("items")):
        normalized = normalize_state_price_row(row, default_listing=default_listing)
        if normalized:
            index[(normalized["listing_id"], normalized["stay_date"])] = normalized
    if index:
        return index
    for row in iter_state_rows(state):
        normalized = normalize_state_price_row(row, default_listing=default_listing)
        if normalized:
            index[(normalized["listing_id"], normalized["stay_date"])] = normalized
    return index


def index_pricelabs_overrides(state: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    default_listing = provider_state_listing_id(state)
    candidates = [
        state.get("overrides"),
        state.get("snapshot", {}).get("overrides") if isinstance(state.get("snapshot"), dict) else None,
        state.get("snapshot"),
    ]
    index: dict[tuple[str, str], dict[str, Any]] = {}
    for candidate in candidates:
        for row in iter_override_rows(candidate):
            normalized = normalize_override_row(row, default_listing=default_listing)
            if normalized:
                index[(normalized["listing_id"], normalized["stay_date"])] = normalized
    return index


def provider_state_listing_id(state: dict[str, Any]) -> str:
    listing = state.get("listing")
    if isinstance(listing, dict) and listing.get("id"):
        return str(listing["id"]).strip()
    return str(state.get("listing_id") or state.get("listingId") or "").strip()


def normalize_state_price_row(row: dict[str, Any], *, default_listing: str) -> dict[str, Any] | None:
    try:
        stay_date = parse_date(first_present_key(row, STATE_DATE_KEYS), "date").isoformat()
        price = parse_money(first_present_key(row, STATE_PRICE_KEYS), "price")
    except (ValueError, TypeError):
        return None
    listing_id = str(row.get("listing_id") or row.get("listingId") or default_listing).strip()
    if not listing_id:
        return None
    currency = optional_currency(first_present_key(row, STATE_CURRENCY_KEYS))
    return {
        "listing_id": listing_id,
        "stay_date": stay_date,
        "price": str(price),
        "currency": currency,
        "available": optional_bool(row.get("available")),
        "min_stay": optional_sync_int(first_present_key(row, ("min_stay", "minimum_stay", "minimum_nights", "min_nights"))),
        "raw_status": optional_sync_text(row.get("raw_status") or row.get("status")),
        "source": row.get("source"),
        "evidence_ref": row.get("evidence_ref"),
    }


def normalize_override_row(row: dict[str, Any], *, default_listing: str) -> dict[str, Any] | None:
    try:
        stay_date = parse_date(first_present_key(row, STATE_DATE_KEYS), "date").isoformat()
    except (ValueError, TypeError):
        return None
    listing_id = str(row.get("listing_id") or row.get("listingId") or default_listing).strip()
    if not listing_id:
        return None
    price_value = first_present_key(row, STATE_PRICE_KEYS)
    price = None
    if price_value not in (None, ""):
        try:
            price = str(parse_money(price_value, "price"))
        except ValueError:
            price = None
    return {
        "listing_id": listing_id,
        "stay_date": stay_date,
        "price": price,
        "currency": optional_currency(first_present_key(row, STATE_CURRENCY_KEYS)),
        "price_type": optional_sync_text(row.get("price_type")),
        "min_price": optional_money_text(row.get("min_price")),
        "max_price": optional_money_text(row.get("max_price")),
    }


def iter_state_rows(payload: Any) -> Iterable[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                if has_state_price_shape(item):
                    yield item
                else:
                    yield from iter_state_rows(item)
        return
    if not isinstance(payload, dict):
        return
    if has_state_price_shape(payload):
        yield payload
        return
    yielded = False
    for key in STATE_ROW_CONTAINER_KEYS:
        value = payload.get(key)
        if isinstance(value, (dict, list)):
            for row in iter_state_rows(value):
                yielded = True
                yield row
    if yielded:
        return
    for value in payload.values():
        if isinstance(value, (dict, list)):
            yield from iter_state_rows(value)


def iter_override_rows(payload: Any) -> Iterable[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                if has_override_shape(item):
                    yield item
                else:
                    yield from iter_override_rows(item)
        return
    if not isinstance(payload, dict):
        return
    if has_override_shape(payload):
        yield payload
        return
    yielded = False
    for key in OVERRIDE_ROW_CONTAINER_KEYS:
        value = payload.get(key)
        if isinstance(value, (dict, list)):
            for row in iter_override_rows(value):
                yielded = True
                yield row
    if yielded:
        return
    for value in payload.values():
        if isinstance(value, (dict, list)):
            yield from iter_override_rows(value)


def has_state_price_shape(row: dict[str, Any]) -> bool:
    return first_present_key(row, STATE_DATE_KEYS) is not None and first_present_key(row, STATE_PRICE_KEYS) is not None


def has_override_shape(row: dict[str, Any]) -> bool:
    return first_present_key(row, STATE_DATE_KEYS) is not None and (
        "price_type" in row or first_present_key(row, STATE_PRICE_KEYS) is not None
    )


def provider_match_row(
    observed: dict[str, Any] | None,
    target: dict[str, Any],
    *,
    include_availability: bool = False,
) -> dict[str, Any]:
    if not observed:
        payload = {
            "status": SYNC_CHECK_MISSING,
            "observed_price": None,
            "target_price": target["target_price"],
            "currency": None,
        }
        if include_availability:
            payload.update({"available": None, "min_stay": None, "raw_status": None})
        return payload
    price_matches = money_equal(observed.get("price"), target["target_price"])
    currency_matches = currency_equal(observed.get("currency"), target["currency"])
    payload = {
        "status": SYNC_CHECK_MATCH if price_matches and currency_matches else SYNC_CHECK_MISMATCH,
        "observed_price": observed.get("price"),
        "target_price": target["target_price"],
        "currency": observed.get("currency"),
    }
    if include_availability:
        payload.update(
            {
                "available": observed.get("available"),
                "min_stay": observed.get("min_stay"),
                "raw_status": observed.get("raw_status"),
            }
        )
    return payload


def pricelabs_override_match_row(
    observed: dict[str, Any] | None,
    target: dict[str, Any],
) -> dict[str, Any]:
    if not observed:
        return {
            "status": SYNC_CHECK_MISSING,
            "observed_price": None,
            "target_price": target["target_price"],
            "currency": None,
            "price_type": None,
            "min_price": None,
            "max_price": None,
        }
    price_matches = money_equal(observed.get("price"), target["target_price"])
    currency_matches = currency_equal(observed.get("currency"), target["currency"])
    fixed_price = str(observed.get("price_type") or "").strip().lower() == "fixed"
    return {
        "status": SYNC_CHECK_MATCH if price_matches and currency_matches and fixed_price else SYNC_CHECK_MISMATCH,
        "observed_price": observed.get("price"),
        "target_price": target["target_price"],
        "currency": observed.get("currency"),
        "price_type": observed.get("price_type"),
        "min_price": observed.get("min_price"),
        "max_price": observed.get("max_price"),
    }


def sync_status_from_checks(
    override: dict[str, Any],
    effective: dict[str, Any],
    nowistay: dict[str, Any],
) -> str:
    statuses = {override["status"], effective["status"], nowistay["status"]}
    available = nowistay.get("available")
    if statuses == {SYNC_CHECK_MATCH}:
        return SYNC_STATUS_UNAVAILABLE if available is False else SYNC_STATUS_SYNCED
    if override["status"] == SYNC_CHECK_MATCH and statuses <= {SYNC_CHECK_MATCH, SYNC_CHECK_MISMATCH, SYNC_CHECK_MISSING}:
        return SYNC_STATUS_PENDING
    if SYNC_CHECK_MISSING in statuses:
        return SYNC_STATUS_MISSING
    return SYNC_STATUS_MISMATCH


def build_sync_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "targets": len(rows),
        "synced": sum(1 for row in rows if row["status"] == SYNC_STATUS_SYNCED),
        "pending": sum(1 for row in rows if row["status"] == SYNC_STATUS_PENDING),
        "mismatch": sum(1 for row in rows if row["status"] == SYNC_STATUS_MISMATCH),
        "missing": sum(1 for row in rows if row["status"] == SYNC_STATUS_MISSING),
        "unavailable": sum(1 for row in rows if row["status"] == SYNC_STATUS_UNAVAILABLE),
        "pricelabs_overrides_match": sum(
            1 for row in rows if row["pricelabs_override"]["status"] == SYNC_CHECK_MATCH
        ),
        "pricelabs_effective_match": sum(
            1 for row in rows if row["pricelabs_effective"]["status"] == SYNC_CHECK_MATCH
        ),
        "nowistay_ari_match": sum(1 for row in rows if row["nowistay_ari"]["status"] == SYNC_CHECK_MATCH),
    }


def provider_section(schema_version: str, rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    section_rows = [
        {
            "listing_id": row["listing_id"],
            "stay_date": row["stay_date"],
            "target_price": row["target_price"],
            "currency": row["currency"],
            **row[key],
        }
        for row in rows
    ]
    return {
        "schema_version": schema_version,
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "summary": {
            "targets": len(section_rows),
            "matched": sum(1 for row in section_rows if row["status"] == SYNC_CHECK_MATCH),
            "mismatched": sum(1 for row in section_rows if row["status"] == SYNC_CHECK_MISMATCH),
            "missing": sum(1 for row in section_rows if row["status"] == SYNC_CHECK_MISSING),
        },
        "rows": section_rows,
    }


def state_input_summary(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": state.get("schema_version"),
        "listing_id": provider_state_listing_id(state) or None,
        "property_id": state.get("property_id"),
        "observed_at": state.get("observed_at"),
        "source": state.get("source"),
        "items": len(state.get("items", [])) if isinstance(state.get("items"), list) else None,
    }


def money_equal(left: Any, right: Any) -> bool:
    if left in (None, "") or right in (None, ""):
        return False
    try:
        return parse_money(left, "left") == parse_money(right, "right")
    except ValueError:
        return False


def currency_equal(left: Any, right: Any) -> bool:
    if left in (None, ""):
        return True
    return str(left).strip().upper() == str(right or "").strip().upper()


def first_present_key(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def optional_money_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return str(parse_money(value, "price"))
    except ValueError:
        return None


def optional_currency(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip().upper()
    return text if len(text) == 3 and text.isalpha() else None


def optional_sync_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def optional_sync_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def optional_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return value > 0
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "open", "available"}:
        return True
    if text in {"0", "false", "no", "n", "closed", "unavailable", "blocked"}:
        return False
    return None


def normalize_apply_inputs(
    *,
    plan_payload: dict[str, Any],
    approval_entries: list[ApprovalLedgerEntry],
    pms: str,
    exact_listing: str,
    exact_dates: list[str],
    execution_id: str,
    after_snapshot_path: str,
    max_dates_per_chunk: int,
) -> dict[str, Any]:
    if max_dates_per_chunk <= 0:
        raise ValueError("max_dates_per_chunk must be positive")
    pms_name = str(pms or "").strip()
    listing_id = str(exact_listing or "").strip()
    run_id = str(execution_id or "").strip()
    after_path = str(after_snapshot_path or "").strip()
    if not pms_name:
        raise ValueError("pms is required")
    if not listing_id:
        raise ValueError("exact listing is required")
    if not run_id:
        raise ValueError("execution_id is required")
    if not after_path:
        raise ValueError("after_snapshot_path is required")
    plan_id = str(plan_payload.get("id") or "").strip()
    if not plan_id:
        raise ValueError("plan id is required")
    if plan_payload.get("writes_enabled") is not False or plan_payload.get("mode") != "review-only":
        raise ValueError("apply-approved requires a review-only plan with writes_enabled=false")
    changes = normalize_apply_changes(plan_payload.get("changes"))
    if not changes:
        raise ValueError("apply-approved requires at least one plan change")
    digest = plan_hash(plan_payload)
    dates = normalize_exact_dates(exact_dates)
    expected_scope = {(listing_id, date) for date in dates}
    actual_scope = {(change["listing_id"], change["stay_date"]) for change in changes}
    if actual_scope != expected_scope:
        raise ValueError("exact listing/date scope must match the full plan change set")
    approved_entry = latest_approved_entry(approval_entries, plan_id=plan_id, digest=digest)
    if approved_entry is None:
        raise ValueError("no approved ledger entry for exact plan hash")
    return {
        "plan_id": plan_id,
        "plan_hash": digest,
        "approval_entry": approved_entry,
        "changes": sorted(changes, key=lambda item: item["stay_date"]),
    }


def normalize_apply_changes(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("plan changes must be a list")
    changes = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"plan change {index} must be an object")
        listing_id = str(item.get("listing_id") or "").strip()
        stay_date = parse_date(str(item.get("stay_date") or ""), "stay_date").isoformat()
        currency = str(item.get("currency") or "").strip().upper()
        after_price = item.get("after_price")
        if not listing_id:
            raise ValueError(f"plan change {index} listing_id is required")
        if not currency:
            raise ValueError(f"plan change {index} currency is required")
        if after_price is None or str(after_price).strip() == "":
            raise ValueError(f"plan change {index} after_price is required")
        changes.append(
            {
                **item,
                "listing_id": listing_id,
                "stay_date": stay_date,
                "currency": currency,
            }
        )
    return changes


def normalize_exact_dates(values: list[str]) -> list[str]:
    dates = [parse_date(value, "exact_dates").isoformat() for value in values if str(value).strip()]
    if not dates:
        raise ValueError("at least one exact date is required")
    if len(set(dates)) != len(dates):
        raise ValueError("duplicate exact dates are not allowed")
    return sorted(dates)


def latest_approved_entry(
    entries: list[ApprovalLedgerEntry],
    *,
    plan_id: str,
    digest: str,
) -> ApprovalLedgerEntry | None:
    approved = [
        entry
        for entry in entries
        if entry.plan_id == plan_id and entry.plan_hash == digest and entry.decision == "approved"
    ]
    if not approved:
        return None
    return sorted(approved, key=lambda entry: entry.decided_at)[-1]


def writer_changes_for_fixed_airbnb_tips(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    writer_changes = []
    for change in changes:
        if change.get("reason") == "airbnb-tip-objective" and change.get("evidence_ref"):
            writer_changes.append({**change, "airbnb_price_tip": change.get("after_price")})
            continue
        writer_changes.append(dict(change))
    return writer_changes


def verify_fake_fixed_override_chunk(request_body: dict[str, Any], status_code: int) -> dict[str, Any]:
    rows = []
    ok_status = 200 <= status_code < 300
    for override in request_body.get("overrides", []):
        price_type = override.get("price_type")
        has_price = override.get("price") not in (None, "")
        status = "stored-override-verified" if ok_status and price_type == "fixed" and has_price else "failed"
        rows.append(
            {
                "date": override.get("date"),
                "target_price": override.get("price"),
                "currency": override.get("currency"),
                "price_type": price_type,
                "status": status,
            }
        )
    return {
        "schema_version": "ratelette.operator.apply_approved.readback/v1",
        "mode": "local-fake-readback",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "summary": {
            "rows": len(rows),
            "verified": sum(1 for row in rows if row["status"] == "stored-override-verified"),
            "failed": sum(1 for row in rows if row["status"] != "stored-override-verified"),
        },
        "rows": rows,
    }


def chunked(items: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def operator_contracts() -> dict[str, Any]:
    return {
        "prepare": {
            "schema_version": OPERATOR_PREPARE_SCHEMA,
            "writes_enabled": False,
            "provider_writes_enabled": False,
        },
        "apply-approved": {
            "schema_version": OPERATOR_APPLY_APPROVED_SCHEMA,
            "requires_approval": True,
            "provider": "pricelabs",
        },
        "check-sync": {
            "schema_version": OPERATOR_CHECK_SYNC_SCHEMA,
            "writes_enabled": False,
            "provider_writes_enabled": False,
        },
    }


def approval_package_without_diff(package: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": package["schema_version"],
        "status": package["status"],
        "writes_enabled": package["writes_enabled"],
        "plan": package["plan"],
        "summary": package["summary"],
        "approval_form": package["approval_form"],
    }


def evidence_links_for_package(bundle: LocalEvidenceBundle) -> list[str]:
    return [
        str(path)
        for group in (
            bundle.manifest.airbnb_tips,
            bundle.manifest.current_prices,
            bundle.manifest.ranges,
            bundle.manifest.booking_history,
        )
        for path in group
    ]


def render_operator_prepare_json(package: dict[str, Any]) -> str:
    return json.dumps(package, indent=2, sort_keys=True) + "\n"


def render_operator_prepare_text(package: dict[str, Any]) -> str:
    lines = [
        "Ratelette operator prepare",
        f"Status: {package['status']}",
        "Mode: prepare",
        "Writes enabled: no",
        "Provider writes enabled: no",
        f"Listing: {package['listing_id']}",
        f"Plan: {package['plan']['id']}",
        f"Plan hash: {package['plan']['hash']}",
        f"Ready changes: {package['summary']['ready']}",
        f"Held dates: {package['summary']['held']}",
        f"Already matching: {package['summary']['already_matching']}",
        "Warnings:",
    ]
    warnings = package["summary"]["warnings"]
    lines.extend(f"- {key}: {value}" for key, value in sorted(warnings.items())) if warnings else lines.append("- none")
    lines.append("Blockers:")
    blockers = package["summary"]["blockers"]
    lines.extend(f"- {key}: {value}" for key, value in sorted(blockers.items())) if blockers else lines.append("- none")
    return "\n".join(lines) + "\n"


def render_operator_apply_approved_json(package: dict[str, Any]) -> str:
    return json.dumps(package, indent=2, sort_keys=True) + "\n"


def render_operator_apply_approved_text(package: dict[str, Any]) -> str:
    summary = package["summary"]
    lines = [
        "Ratelette operator apply-approved",
        f"Mode: {package['mode']}",
        f"Transport: {package['transport']}",
        "Writes enabled: no",
        "Provider writes enabled: no",
        f"Provider: {package['provider']}",
        f"Listing: {package['listing_id']}",
        f"Plan: {package['plan']['id']}",
        f"Plan hash: {package['plan']['hash']}",
        f"Approved dates: {summary['approved_dates']}",
        f"Chunks: {summary['chunks']}",
        f"Attempted: {summary['attempted']}",
        f"Written: {summary['written']}",
        f"Verified: {summary['verified']}",
        f"Failed: {summary['failed']}",
    ]
    return "\n".join(lines) + "\n"


def render_operator_check_sync_json(package: dict[str, Any]) -> str:
    return json.dumps(package, indent=2, sort_keys=True) + "\n"


def render_operator_check_sync_text(package: dict[str, Any]) -> str:
    summary = package["summary"]
    lines = [
        "Ratelette operator check-sync",
        "Mode: check-sync",
        "Writes enabled: no",
        "Provider writes enabled: no",
        f"Plan: {package['plan']['id']}",
        f"Plan hash: {package['plan']['hash']}",
        f"Targets: {summary['targets']}",
        f"Synced: {summary['synced']}",
        f"Pending: {summary['pending']}",
        f"Mismatch: {summary['mismatch']}",
        f"Missing: {summary['missing']}",
        f"Unavailable: {summary['unavailable']}",
        f"PriceLabs stored overrides matching: {summary['pricelabs_overrides_match']}",
        f"PriceLabs effective matching: {summary['pricelabs_effective_match']}",
        f"Nowistay ARI matching: {summary['nowistay_ari_match']}",
    ]
    return "\n".join(lines) + "\n"


def render_target_readback_csv(package: dict[str, Any]) -> str:
    lines = ["date,target_price,currency,status,chunk"]
    for chunk in package["chunks"]:
        for row in chunk["readback_verification"]["rows"]:
            lines.append(
                ",".join(
                    [
                        str(row.get("date") or ""),
                        str(row.get("target_price") or ""),
                        str(row.get("currency") or ""),
                        str(row.get("status") or ""),
                        str(chunk["index"]),
                    ]
                )
            )
    return "\n".join(lines) + "\n"


def render_target_sync_check_csv(package: dict[str, Any]) -> str:
    output = StringIO()
    fieldnames = [
        "date",
        "listing_id",
        "target_price",
        "currency",
        "status",
        "pricelabs_override_status",
        "pricelabs_override_price",
        "pricelabs_override_price_type",
        "pricelabs_effective_status",
        "pricelabs_effective_price",
        "nowistay_ari_status",
        "nowistay_ari_price",
        "nowistay_available",
        "nowistay_min_stay",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in package["rows"]:
        writer.writerow(
            {
                "date": row["stay_date"],
                "listing_id": row["listing_id"],
                "target_price": row["target_price"],
                "currency": row["currency"],
                "status": row["status"],
                "pricelabs_override_status": row["pricelabs_override"]["status"],
                "pricelabs_override_price": row["pricelabs_override"]["observed_price"],
                "pricelabs_override_price_type": row["pricelabs_override"]["price_type"],
                "pricelabs_effective_status": row["pricelabs_effective"]["status"],
                "pricelabs_effective_price": row["pricelabs_effective"]["observed_price"],
                "nowistay_ari_status": row["nowistay_ari"]["status"],
                "nowistay_ari_price": row["nowistay_ari"]["observed_price"],
                "nowistay_available": row["nowistay_ari"].get("available"),
                "nowistay_min_stay": row["nowistay_ari"].get("min_stay"),
            }
        )
    return output.getvalue()


def render_approval_request_markdown(package: dict[str, Any], plan_payload: dict[str, Any]) -> str:
    lines = [
        "# Ratelette Approval Request",
        "",
        f"Status: `{package['status']}`",
        f"Listing: `{package['listing_id']}`",
        f"Property: `{package['property_id']}`",
        f"Plan ID: `{package['plan']['id']}`",
        f"Plan hash: `{package['plan']['hash']}`",
        "",
        "## Scope",
        "",
        "- Provider write scope: PriceLabs only.",
        "- Write mode: approved Airbnb-tip fixed final prices only.",
        "- Nowistay writes: no.",
        "- Airbnb direct writes: no.",
        "- Availability, min-stay, stop-sell, CTA, CTD, restrictions: no.",
        "",
        "## Ready Dates",
        "",
    ]
    ready_rows = [row for row in package["normalized_tip_rows"] if row["status"] == "ready"]
    if ready_rows:
        for row in ready_rows:
            lines.append(
                f"- `{row['stay_date']}`: `{row['current_price']}` -> `{row['target_price']}` {row['currency']}"
            )
    else:
        lines.append("- none")
    lines.extend(["", "## Held Dates", ""])
    held_rows = [row for row in package["normalized_tip_rows"] if row["status"] == "held"]
    if held_rows:
        for row in held_rows:
            lines.append(f"- `{row['stay_date']}`: {', '.join(row['blockers'])}")
    else:
        lines.append("- none")
    lines.extend(["", "## Approval Wording", ""])
    if ready_rows:
        date_prices = ", ".join(f"{row['stay_date']}={row['target_price']} {row['currency']}" for row in ready_rows)
        lines.append(
            "Approve Ratelette apply-approved for "
            f"plan `{package['plan']['id']}`, hash `{package['plan']['hash']}`, "
            f"PriceLabs listing `{package['listing_id']}` only, dates: {date_prices}."
        )
    else:
        lines.append("No approvable dates are present in this package.")
    lines.extend(["", "## Plan Changes", ""])
    for change in plan_payload.get("changes", []):
        lines.append(
            f"- `{change['stay_date']}`: `{change['before_price']}` -> `{change['after_price']}` "
            f"{change['currency']} ({change['reason']})"
        )
    if not plan_payload.get("changes"):
        lines.append("- none")
    return "\n".join(lines) + "\n"


def normalize_generated_at(value: datetime | str | None) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        return parse_datetime(value, "generated_at")
    return datetime.now(timezone.utc).replace(microsecond=0)


def tip_sort_key(item: AirbnbPriceTipEvidence) -> tuple[str, str, str]:
    return (
        item.captured_at or "",
        item.screenshot_ref or "",
        str(item.price_tip) if item.price_tip is not None else "",
    )


def tip_fingerprint(item: AirbnbPriceTipEvidence) -> tuple[str, str | None, str | None]:
    return (str(item.price_tip), item.currency, item.screenshot_ref)


def tip_payload(item: AirbnbPriceTipEvidence) -> dict[str, Any]:
    return serialize_evidence(item)


def count_values(values: Iterable[Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        key = str(value).strip() or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))
