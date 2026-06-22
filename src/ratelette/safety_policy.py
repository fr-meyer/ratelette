from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any, Iterable

from ratelette.plans import (
    APPROVAL_STATUS_BLOCKED,
    APPROVAL_STATUS_REVIEWABLE,
    PlanChange,
    PlanEnvelope,
)
from ratelette.ranges import parse_date, parse_reference_date
from ratelette.storage import (
    PriceHistoryRecord,
    latest_price_history_from_records,
    price_history_from_mapping,
)


PLAN_SAFETY_REPORT_SCHEMA = "ratelette.plan_safety_report/v1"

CODE_MISSING_PREVIOUS_STATE = "missing-previous-state"
CODE_DELTA_PERCENT = "delta-percent-threshold"
CODE_DELTA_ABSOLUTE = "delta-absolute-threshold"
CODE_NEAR_TERM_DELTA_PERCENT = "near-term-delta-percent-threshold"
CODE_NEAR_TERM_DELTA_ABSOLUTE = "near-term-delta-absolute-threshold"


@dataclass(frozen=True)
class PlanSafetyPolicy:
    max_delta_percent: Decimal | str = Decimal("0.25")
    max_delta_absolute: Decimal | str = Decimal("100")
    near_term_days: int = 14
    near_term_max_delta_percent: Decimal | str = Decimal("0.10")
    near_term_max_delta_absolute: Decimal | str = Decimal("50")
    require_previous_state: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_delta_percent", Decimal(str(self.max_delta_percent)))
        object.__setattr__(self, "max_delta_absolute", Decimal(str(self.max_delta_absolute)))
        object.__setattr__(
            self,
            "near_term_max_delta_percent",
            Decimal(str(self.near_term_max_delta_percent)),
        )
        object.__setattr__(
            self,
            "near_term_max_delta_absolute",
            Decimal(str(self.near_term_max_delta_absolute)),
        )
        if self.max_delta_percent < 0:
            raise ValueError("max_delta_percent must be non-negative")
        if self.max_delta_absolute < 0:
            raise ValueError("max_delta_absolute must be non-negative")
        if self.near_term_days < 0:
            raise ValueError("near_term_days must be non-negative")
        if self.near_term_max_delta_percent < 0:
            raise ValueError("near_term_max_delta_percent must be non-negative")
        if self.near_term_max_delta_absolute < 0:
            raise ValueError("near_term_max_delta_absolute must be non-negative")

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_delta_percent": str(self.max_delta_percent),
            "max_delta_absolute": str(self.max_delta_absolute),
            "near_term_days": self.near_term_days,
            "near_term_max_delta_percent": str(self.near_term_max_delta_percent),
            "near_term_max_delta_absolute": str(self.near_term_max_delta_absolute),
            "require_previous_state": self.require_previous_state,
        }


@dataclass(frozen=True)
class PlanSafetyIssue:
    listing_id: str
    stay_date: date
    code: str
    message: str
    approval_blocked: bool = True
    before_price: Decimal | None = None
    after_price: Decimal | None = None
    previous_price: Decimal | None = None
    delta: Decimal | None = None
    delta_percent: Decimal | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stay_date", parse_date(self.stay_date, "stay_date"))

    def as_dict(self) -> dict[str, Any]:
        return {
            "listing_id": self.listing_id,
            "stay_date": self.stay_date.isoformat(),
            "code": self.code,
            "message": self.message,
            "approval_blocked": self.approval_blocked,
            "before_price": decimal_or_none(self.before_price),
            "after_price": decimal_or_none(self.after_price),
            "previous_price": decimal_or_none(self.previous_price),
            "delta": decimal_or_none(self.delta),
            "delta_percent": decimal_or_none(self.delta_percent),
        }


@dataclass(frozen=True)
class PlanSafetyReport:
    plan_id: str
    reference_date: date
    status: str
    approval_blocked: bool
    policy: PlanSafetyPolicy
    issues: list[PlanSafetyIssue]

    @property
    def blocking_codes(self) -> list[str]:
        return sorted({issue.code for issue in self.issues if issue.approval_blocked})

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PLAN_SAFETY_REPORT_SCHEMA,
            "plan_id": self.plan_id,
            "reference_date": self.reference_date.isoformat(),
            "status": self.status,
            "approval_blocked": self.approval_blocked,
            "blocking_codes": self.blocking_codes,
            "policy": self.policy.as_dict(),
            "summary": {
                "issues": len(self.issues),
                "approval_blocked": sum(1 for issue in self.issues if issue.approval_blocked),
                "counts": count_issue_codes(self.issues),
            },
            "issues": [issue.as_dict() for issue in self.issues],
        }


def evaluate_plan_safety(
    plan: PlanEnvelope,
    *,
    previous_prices: Iterable[PriceHistoryRecord | dict[str, Any]] = (),
    policy: PlanSafetyPolicy | None = None,
    reference_date: date | str | None = None,
) -> PlanSafetyReport:
    active_policy = policy or PlanSafetyPolicy()
    ref_date = parse_reference_date(reference_date)
    history = normalize_history(previous_prices)
    issues: list[PlanSafetyIssue] = []
    for change in plan.changes:
        previous = latest_price_history_from_records(
            history,
            listing_id=change.listing_id,
            stay_date=change.stay_date,
            observed_before=plan.created_at,
        )
        if previous is None:
            if active_policy.require_previous_state:
                issues.append(missing_previous_state_issue(change))
            continue
        issues.extend(evaluate_change_delta(change, previous=previous, policy=active_policy, reference_date=ref_date))

    approval_blocked = any(issue.approval_blocked for issue in issues)
    return PlanSafetyReport(
        plan_id=plan.id,
        reference_date=ref_date,
        status=APPROVAL_STATUS_BLOCKED if approval_blocked else APPROVAL_STATUS_REVIEWABLE,
        approval_blocked=approval_blocked,
        policy=active_policy,
        issues=issues,
    )


def evaluate_change_delta(
    change: PlanChange,
    *,
    previous: PriceHistoryRecord,
    policy: PlanSafetyPolicy,
    reference_date: date,
) -> list[PlanSafetyIssue]:
    issues: list[PlanSafetyIssue] = []
    delta = change.after_price - previous.price
    absolute_delta = abs(delta)
    delta_percent = absolute_delta / previous.price if previous.price > 0 else Decimal("1")

    if absolute_delta >= policy.max_delta_absolute:
        issues.append(
            delta_issue(
                change,
                previous=previous,
                code=CODE_DELTA_ABSOLUTE,
                delta=delta,
                delta_percent=delta_percent,
                message=f"absolute delta {absolute_delta} meets threshold {policy.max_delta_absolute}",
            )
        )
    if delta_percent >= policy.max_delta_percent:
        issues.append(
            delta_issue(
                change,
                previous=previous,
                code=CODE_DELTA_PERCENT,
                delta=delta,
                delta_percent=delta_percent,
                message=f"percent delta {delta_percent} meets threshold {policy.max_delta_percent}",
            )
        )

    if (change.stay_date - reference_date).days <= policy.near_term_days:
        if absolute_delta >= policy.near_term_max_delta_absolute:
            issues.append(
                delta_issue(
                    change,
                    previous=previous,
                    code=CODE_NEAR_TERM_DELTA_ABSOLUTE,
                    delta=delta,
                    delta_percent=delta_percent,
                    message=(
                        f"near-term absolute delta {absolute_delta} meets threshold "
                        f"{policy.near_term_max_delta_absolute}"
                    ),
                )
            )
        if delta_percent >= policy.near_term_max_delta_percent:
            issues.append(
                delta_issue(
                    change,
                    previous=previous,
                    code=CODE_NEAR_TERM_DELTA_PERCENT,
                    delta=delta,
                    delta_percent=delta_percent,
                    message=(
                        f"near-term percent delta {delta_percent} meets threshold "
                        f"{policy.near_term_max_delta_percent}"
                    ),
                )
            )
    return issues


def mark_plan_safety(plan: PlanEnvelope, report: PlanSafetyReport) -> PlanEnvelope:
    return replace(
        plan,
        approval_status=report.status,
        approval_blockers=report.blocking_codes,
    )


def render_plan_safety_json(report: PlanSafetyReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"


def render_plan_safety_text(report: PlanSafetyReport) -> str:
    lines = [
        "Ratelette plan safety report",
        f"Plan: {report.plan_id}",
        f"Status: {report.status}",
        f"Approval blocked: {'yes' if report.approval_blocked else 'no'}",
        f"Issues: {len(report.issues)}",
    ]
    for issue in report.issues:
        lines.append(
            f"- {issue.stay_date.isoformat()} {issue.listing_id} "
            f"{issue.code}: {issue.message}"
        )
    if not report.issues:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def normalize_history(
    previous_prices: Iterable[PriceHistoryRecord | dict[str, Any]],
) -> list[PriceHistoryRecord]:
    return [
        item if isinstance(item, PriceHistoryRecord) else price_history_from_mapping(item)
        for item in previous_prices
    ]


def missing_previous_state_issue(change: PlanChange) -> PlanSafetyIssue:
    return PlanSafetyIssue(
        listing_id=change.listing_id,
        stay_date=change.stay_date,
        code=CODE_MISSING_PREVIOUS_STATE,
        message="previous trusted current price is required before approval",
        before_price=change.before_price,
        after_price=change.after_price,
    )


def delta_issue(
    change: PlanChange,
    *,
    previous: PriceHistoryRecord,
    code: str,
    delta: Decimal,
    delta_percent: Decimal,
    message: str,
) -> PlanSafetyIssue:
    return PlanSafetyIssue(
        listing_id=change.listing_id,
        stay_date=change.stay_date,
        code=code,
        message=message,
        before_price=change.before_price,
        after_price=change.after_price,
        previous_price=previous.price,
        delta=delta,
        delta_percent=delta_percent.quantize(Decimal("0.0001")),
    )


def count_issue_codes(issues: list[PlanSafetyIssue]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.code] = counts.get(issue.code, 0) + 1
    return dict(sorted(counts.items()))


def decimal_or_none(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None
