from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Iterable
from uuid import uuid4

from ratelette.comparison import (
    FLAG_MISSING_RANGE,
    FLAG_STALE_EVIDENCE,
    PriceComparisonReport,
)
from ratelette.ranges import parse_date, parse_datetime, parse_money


PLAN_ENVELOPE_SCHEMA = "ratelette.plan_envelope/v1"
RISK_LARGE_DELTA = "large-delta"
APPROVAL_STATUS_REVIEWABLE = "reviewable"
APPROVAL_STATUS_BLOCKED = "approval-blocked"


class PlanRefusal(ValueError):
    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__("; ".join(reasons))


@dataclass(frozen=True)
class ProposedPriceTarget:
    listing_id: str
    stay_date: date
    target_price: Decimal
    reason: str
    evidence_ref: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "stay_date", parse_date(self.stay_date, "stay_date"))
        object.__setattr__(self, "target_price", parse_money(self.target_price, "target_price"))


@dataclass(frozen=True)
class PlanChange:
    listing_id: str
    stay_date: date
    currency: str
    before_price: Decimal
    after_price: Decimal
    reason: str
    evidence_ref: str
    risk_flags: list[str]

    def as_dict(self) -> dict[str, Any]:
        delta = self.after_price - self.before_price
        delta_percent = None
        if self.before_price > 0:
            delta_percent = str((delta / self.before_price).quantize(Decimal("0.0001")))
        return {
            "listing_id": self.listing_id,
            "stay_date": self.stay_date.isoformat(),
            "currency": self.currency,
            "before_price": str(self.before_price),
            "after_price": str(self.after_price),
            "delta": str(delta),
            "delta_percent": delta_percent,
            "reason": self.reason,
            "evidence_ref": self.evidence_ref,
            "risk_flags": self.risk_flags,
        }


@dataclass(frozen=True)
class ApprovalRecord:
    approver: str
    decision: str
    approved_at: datetime
    note: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "approved_at", parse_datetime(self.approved_at, "approved_at"))

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["approved_at"] = self.approved_at.isoformat()
        return data


@dataclass(frozen=True)
class PlanEnvelope:
    id: str
    created_at: datetime
    mode: str
    writes_enabled: bool
    trusted_current_state: bool
    requires_human_approval: bool
    changes: list[PlanChange]
    approvals: list[ApprovalRecord]
    approval_status: str = APPROVAL_STATUS_REVIEWABLE
    approval_blockers: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PLAN_ENVELOPE_SCHEMA,
            "id": self.id,
            "created_at": self.created_at.isoformat(),
            "mode": self.mode,
            "writes_enabled": self.writes_enabled,
            "trusted_current_state": self.trusted_current_state,
            "requires_human_approval": self.requires_human_approval,
            "approval_status": self.approval_status,
            "approval_blockers": self.approval_blockers,
            "changes": [change.as_dict() for change in self.changes],
            "approvals": [approval.as_dict() for approval in self.approvals],
        }


def proposed_target_from_mapping(data: dict[str, Any]) -> ProposedPriceTarget:
    return ProposedPriceTarget(
        listing_id=data.get("listing_id") or "",
        stay_date=data.get("stay_date") or data.get("date") or "",
        target_price=data.get("target_price") or data.get("after_price"),
        reason=data.get("reason") or "",
        evidence_ref=data.get("evidence_ref") or "",
    )


def build_plan_envelope(
    comparison: PriceComparisonReport,
    proposed_targets: Iterable[ProposedPriceTarget | dict[str, Any]],
    *,
    trusted_current_state: bool,
    created_at: datetime | str | None = None,
    large_delta_percent: Decimal | str = Decimal("0.20"),
) -> PlanEnvelope:
    proposals = [
        item if isinstance(item, ProposedPriceTarget) else proposed_target_from_mapping(item)
        for item in proposed_targets
    ]
    refusal_reasons = refusal_reasons_for_plan(
        comparison,
        proposals,
        trusted_current_state=trusted_current_state,
    )
    if refusal_reasons:
        raise PlanRefusal(refusal_reasons)

    comparison_index = {
        (item.current.listing_id, item.current.stay_date): item
        for item in comparison.items
    }
    threshold = Decimal(str(large_delta_percent))
    changes = []
    for proposal in proposals:
        item = comparison_index[(proposal.listing_id, proposal.stay_date)]
        flags = list(item.flags)
        if is_large_delta(item.current.price, proposal.target_price, threshold):
            flags.append(RISK_LARGE_DELTA)
        changes.append(
            PlanChange(
                listing_id=proposal.listing_id,
                stay_date=proposal.stay_date,
                currency=item.current.currency,
                before_price=item.current.price,
                after_price=proposal.target_price,
                reason=proposal.reason,
                evidence_ref=proposal.evidence_ref,
                risk_flags=sorted(set(flags)),
            )
        )

    return PlanEnvelope(
        id=str(uuid4()),
        created_at=parse_datetime(created_at, "created_at") if created_at else datetime.now(timezone.utc),
        mode="review-only",
        writes_enabled=False,
        trusted_current_state=True,
        requires_human_approval=True,
        changes=changes,
        approvals=[],
    )


def refusal_reasons_for_plan(
    comparison: PriceComparisonReport,
    proposals: list[ProposedPriceTarget],
    *,
    trusted_current_state: bool,
) -> list[str]:
    if not trusted_current_state:
        return ["trusted current-state comparison is required"]

    comparison_index = {
        (item.current.listing_id, item.current.stay_date): item
        for item in comparison.items
    }
    reasons: list[str] = []
    for proposal in proposals:
        key = (proposal.listing_id, proposal.stay_date)
        item = comparison_index.get(key)
        if item is None:
            reasons.append(
                f"missing current-state comparison for {proposal.listing_id} {proposal.stay_date.isoformat()}"
            )
            continue
        if FLAG_MISSING_RANGE in item.flags:
            reasons.append(
                f"missing local range for {proposal.listing_id} {proposal.stay_date.isoformat()}"
            )
        if FLAG_STALE_EVIDENCE in item.flags:
            reasons.append(
                f"stale current-state evidence for {proposal.listing_id} {proposal.stay_date.isoformat()}"
            )
    return reasons


def is_large_delta(before_price: Decimal, after_price: Decimal, threshold: Decimal) -> bool:
    if before_price <= 0:
        return True
    return abs(after_price - before_price) / before_price >= threshold


def record_human_approval(
    plan: PlanEnvelope,
    *,
    approver: str,
    decision: str,
    approved_at: datetime | str | None = None,
    note: str | None = None,
) -> PlanEnvelope:
    if not approver.strip():
        raise ValueError("approver is required")
    if decision not in {"approved", "rejected"}:
        raise ValueError("decision must be approved or rejected")
    approval = ApprovalRecord(
        approver=approver.strip(),
        decision=decision,
        approved_at=approved_at or datetime.now(timezone.utc),
        note=note,
    )
    return replace(plan, approvals=[*plan.approvals, approval])


def render_plan_json(plan: PlanEnvelope) -> str:
    return json.dumps(plan.as_dict(), indent=2, sort_keys=True) + "\n"


def render_plan_text(plan: PlanEnvelope) -> str:
    lines = [
        "Ratelette review-only plan",
        f"Plan: {plan.id}",
        f"Mode: {plan.mode}",
        "Writes enabled: no",
        f"Changes: {len(plan.changes)}",
    ]
    for change in plan.changes:
        flags = ",".join(change.risk_flags) if change.risk_flags else "ok"
        lines.append(
            f"{change.stay_date.isoformat()} {change.listing_id} "
            f"{change.before_price}->{change.after_price} {change.currency} "
            f"[{change.reason}; {flags}]"
        )
    return "\n".join(lines) + "\n"
