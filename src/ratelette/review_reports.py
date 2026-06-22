from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from ratelette.plans import PlanChange, PlanEnvelope, RISK_LARGE_DELTA
from ratelette.ranges import parse_reference_date
from ratelette.recommendations import (
    REASON_AIRBNB_TIP_COMPATIBLE,
    REASON_CURRENT_ABOVE_LOCAL_MAX,
    REASON_CURRENT_BELOW_LOCAL_MIN,
)


PLAN_REVIEW_REPORT_SCHEMA = "ratelette.plan_review_report/v1"

URGENCY_IMMEDIATE = "immediate"
URGENCY_NEAR_TERM = "near-term"
URGENCY_UPCOMING = "upcoming"
URGENCY_LATER = "later"

TAG_CHRISTMAS_MARKET = "christmas-market"
TAG_EVENT_OR_HOLIDAY = "event-or-holiday"
TAG_WEAK_WEEKDAY = "weak-weekday"
TAG_WEEKEND = "weekend"

BUCKET_NEAR_TERM = "near-term"
BUCKET_LARGE_DELTA = "large-delta"
BUCKET_CHRISTMAS_MARKET = "christmas-market"
BUCKET_EVENT_OR_HOLIDAY = "event-or-holiday"
BUCKET_WEAK_WEEKDAY = "weak-weekday"
BUCKET_BELOW_FLOOR = "below-floor"
BUCKET_AIRBNB_TIP_LARGE_DELTA = "airbnb-tip-large-delta"


@dataclass(frozen=True)
class PrioritizedPlanChange:
    change: PlanChange
    urgency: str
    tags: list[str]
    review_reasons: list[str]
    priority_score: int

    def as_dict(self) -> dict[str, Any]:
        data = self.change.as_dict()
        data["urgency"] = self.urgency
        data["tags"] = self.tags
        data["review_reasons"] = self.review_reasons
        data["priority_score"] = self.priority_score
        return data


@dataclass(frozen=True)
class PlanReviewReport:
    plan_id: str
    reference_date: date
    total_changes: int
    top_actions: list[PrioritizedPlanChange]
    needs_human_review: list[PrioritizedPlanChange]
    action_buckets: dict[str, list[PrioritizedPlanChange]]
    counts: dict[str, dict[str, int]]

    def as_dict(self) -> dict[str, Any]:
        bucket_counts = {
            bucket: len(items)
            for bucket, items in self.action_buckets.items()
        }
        return {
            "schema_version": PLAN_REVIEW_REPORT_SCHEMA,
            "plan_id": self.plan_id,
            "reference_date": self.reference_date.isoformat(),
            "summary": {
                "total_changes": self.total_changes,
                "top_actions": len(self.top_actions),
                "needs_human_review": len(self.needs_human_review),
                "action_buckets": bucket_counts,
                "counts": self.counts,
            },
            "top_actions": [item.as_dict() for item in self.top_actions],
            "needs_human_review": [item.as_dict() for item in self.needs_human_review],
            "action_buckets": {
                bucket: [item.as_dict() for item in items]
                for bucket, items in self.action_buckets.items()
            },
        }


def build_plan_review_report(
    plan: PlanEnvelope,
    *,
    reference_date: date | str | None = None,
    top_limit: int = 20,
    bucket_limit: int = 10,
) -> PlanReviewReport:
    if top_limit < 0:
        raise ValueError("top_limit must be non-negative")
    if bucket_limit < 0:
        raise ValueError("bucket_limit must be non-negative")
    ref_date = parse_reference_date(reference_date)
    prioritized = [
        prioritize_change(change, reference_date=ref_date)
        for change in plan.changes
    ]
    prioritized.sort(
        key=lambda item: (
            -item.priority_score,
            item.change.stay_date,
            item.change.listing_id,
            item.change.reason,
        )
    )
    needs_review = [item for item in prioritized if item.review_reasons]
    return PlanReviewReport(
        plan_id=plan.id,
        reference_date=ref_date,
        total_changes=len(plan.changes),
        top_actions=prioritized[:top_limit],
        needs_human_review=needs_review,
        action_buckets=build_action_buckets(prioritized, bucket_limit=bucket_limit),
        counts=build_counts(prioritized),
    )


def prioritize_change(change: PlanChange, *, reference_date: date) -> PrioritizedPlanChange:
    urgency = classify_urgency(change.stay_date, reference_date=reference_date)
    tags = classify_tags(change)
    review_reasons = classify_review_reasons(change, urgency=urgency, tags=tags)
    return PrioritizedPlanChange(
        change=change,
        urgency=urgency,
        tags=tags,
        review_reasons=review_reasons,
        priority_score=priority_score(change, urgency=urgency, tags=tags, review_reasons=review_reasons),
    )


def classify_urgency(stay_date: date, *, reference_date: date) -> str:
    lead_days = (stay_date - reference_date).days
    if lead_days <= 14:
        return URGENCY_IMMEDIATE
    if lead_days <= 45:
        return URGENCY_NEAR_TERM
    if lead_days <= 120:
        return URGENCY_UPCOMING
    return URGENCY_LATER


def classify_tags(change: PlanChange) -> list[str]:
    tags: list[str] = []
    text = " ".join([change.reason, change.evidence_ref, *change.risk_flags]).lower()
    if is_christmas_market_date(change.stay_date) or any(
        token in text for token in ("christmas", "noel", "marches-de-noel", "xmas")
    ):
        tags.append(TAG_CHRISTMAS_MARKET)
    if any(token in text for token in ("event", "festival", "holiday", "public_holiday")):
        tags.append(TAG_EVENT_OR_HOLIDAY)

    if change.stay_date.weekday() <= 3:
        tags.append(TAG_WEAK_WEEKDAY)
    else:
        tags.append(TAG_WEEKEND)
    return tags


def classify_review_reasons(change: PlanChange, *, urgency: str, tags: list[str]) -> list[str]:
    reasons: list[str] = []
    if RISK_LARGE_DELTA in change.risk_flags:
        reasons.append(RISK_LARGE_DELTA)
    if urgency in {URGENCY_IMMEDIATE, URGENCY_NEAR_TERM}:
        reasons.append(urgency)
    if TAG_CHRISTMAS_MARKET in tags:
        reasons.append(TAG_CHRISTMAS_MARKET)
    if TAG_EVENT_OR_HOLIDAY in tags:
        reasons.append(TAG_EVENT_OR_HOLIDAY)
    if change.reason == REASON_AIRBNB_TIP_COMPATIBLE and RISK_LARGE_DELTA in change.risk_flags:
        reasons.append("airbnb-tip-large-delta")
    return sorted(set(reasons))


def priority_score(
    change: PlanChange,
    *,
    urgency: str,
    tags: list[str],
    review_reasons: list[str],
) -> int:
    score = {
        URGENCY_IMMEDIATE: 60,
        URGENCY_NEAR_TERM: 40,
        URGENCY_UPCOMING: 20,
        URGENCY_LATER: 5,
    }[urgency]
    if change.reason == REASON_CURRENT_BELOW_LOCAL_MIN:
        score += 30
    elif change.reason == REASON_AIRBNB_TIP_COMPATIBLE:
        score += 20
    elif change.reason == REASON_CURRENT_ABOVE_LOCAL_MAX:
        score += 20
    if RISK_LARGE_DELTA in change.risk_flags:
        score += 35
    if TAG_CHRISTMAS_MARKET in tags:
        score += 25
    if TAG_EVENT_OR_HOLIDAY in tags:
        score += 20
    if TAG_WEAK_WEEKDAY in tags:
        score += 5
    score += min(abs_decimal(change.after_price - change.before_price), Decimal("100")) // Decimal("10")
    score += len(review_reasons) * 3
    return int(score)


def build_counts(items: list[PrioritizedPlanChange]) -> dict[str, dict[str, int]]:
    counts = {
        "urgency": {},
        "month": {},
        "week": {},
        "reason": {},
        "risk_flag": {},
        "tag": {},
    }
    for item in items:
        increment(counts["urgency"], item.urgency)
        increment(counts["month"], item.change.stay_date.strftime("%Y-%m"))
        increment(counts["week"], f"{item.change.stay_date.isocalendar().year}-W{item.change.stay_date.isocalendar().week:02d}")
        increment(counts["reason"], item.change.reason)
        for flag in item.change.risk_flags or ["ok"]:
            increment(counts["risk_flag"], flag)
        for tag in item.tags:
            increment(counts["tag"], tag)
    return counts


def build_action_buckets(
    items: list[PrioritizedPlanChange],
    *,
    bucket_limit: int,
) -> dict[str, list[PrioritizedPlanChange]]:
    candidates = {
        BUCKET_NEAR_TERM: [
            item for item in items
            if item.urgency in {URGENCY_IMMEDIATE, URGENCY_NEAR_TERM}
        ],
        BUCKET_LARGE_DELTA: [
            item for item in items
            if RISK_LARGE_DELTA in item.change.risk_flags
        ],
        BUCKET_CHRISTMAS_MARKET: [
            item for item in items
            if TAG_CHRISTMAS_MARKET in item.tags
        ],
        BUCKET_EVENT_OR_HOLIDAY: [
            item for item in items
            if TAG_EVENT_OR_HOLIDAY in item.tags
        ],
        BUCKET_WEAK_WEEKDAY: [
            item for item in items
            if TAG_WEAK_WEEKDAY in item.tags
        ],
        BUCKET_BELOW_FLOOR: [
            item for item in items
            if item.change.reason == REASON_CURRENT_BELOW_LOCAL_MIN
        ],
        BUCKET_AIRBNB_TIP_LARGE_DELTA: [
            item for item in items
            if item.change.reason == REASON_AIRBNB_TIP_COMPATIBLE
            and RISK_LARGE_DELTA in item.change.risk_flags
        ],
    }
    return {
        bucket: bucket_items[:bucket_limit]
        for bucket, bucket_items in candidates.items()
        if bucket_items
    }


def render_plan_review_json(report: PlanReviewReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"


def render_plan_review_text(report: PlanReviewReport) -> str:
    lines = [
        "Ratelette prioritized review report",
        f"Plan: {report.plan_id}",
        f"Reference date: {report.reference_date.isoformat()}",
        f"Total changes: {report.total_changes}",
        f"Needs human review: {len(report.needs_human_review)}",
        "",
        "Counts by urgency:",
        *render_counts(report.counts["urgency"]),
        "",
        "Counts by reason:",
        *render_counts(report.counts["reason"]),
        "",
        "Counts by tag:",
        *render_counts(report.counts["tag"]),
        "",
        "Action buckets:",
        *render_action_buckets(report.action_buckets),
        "",
        "Top actions:",
    ]
    lines.extend(render_items(report.top_actions))
    lines.extend(["", "Needs human review:"])
    lines.extend(render_items(report.needs_human_review[:20]))
    return "\n".join(lines) + "\n"


def render_counts(counts: dict[str, int]) -> list[str]:
    if not counts:
        return ["- none"]
    return [f"- {key}: {counts[key]}" for key in sorted(counts)]


def render_items(items: list[PrioritizedPlanChange]) -> list[str]:
    if not items:
        return ["- none"]
    lines = []
    for item in items:
        change = item.change
        tags = ",".join(item.tags) if item.tags else "none"
        risks = ",".join(change.risk_flags) if change.risk_flags else "ok"
        review = ",".join(item.review_reasons) if item.review_reasons else "standard"
        lines.append(
            f"- {change.stay_date.isoformat()} {change.listing_id}: "
            f"{change.before_price}->{change.after_price} {change.currency} "
            f"[{item.urgency}; {change.reason}; risk={risks}; tags={tags}; review={review}; score={item.priority_score}]"
        )
    return lines


def render_action_buckets(action_buckets: dict[str, list[PrioritizedPlanChange]]) -> list[str]:
    if not action_buckets:
        return ["- none"]
    lines: list[str] = []
    for bucket in sorted(action_buckets):
        lines.append(f"- {bucket}: {len(action_buckets[bucket])}")
        for item in action_buckets[bucket][:5]:
            change = item.change
            lines.append(
                f"  - {change.stay_date.isoformat()} {change.listing_id} "
                f"{change.before_price}->{change.after_price} {change.currency} "
                f"[{item.urgency}; score={item.priority_score}]"
            )
    return lines


def is_christmas_market_date(stay_date: date) -> bool:
    return (stay_date.month == 11 and stay_date.day >= 20) or stay_date.month == 12


def increment(counts: dict[str, int], key: str) -> None:
    counts[key] = counts.get(key, 0) + 1


def abs_decimal(value: Decimal) -> Decimal:
    return value.copy_abs()
