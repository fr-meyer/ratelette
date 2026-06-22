from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable

from ratelette.evidence.airbnb import AirbnbPriceTipEvidence
from ratelette.ranges import PriceRange, parse_date, validate_price_ranges


AIRBNB_RECONCILIATION_SCHEMA = "ratelette.airbnb_tip_reconciliation/v1"

STATUS_CANDIDATE_TARGET = "candidate-target"
STATUS_CONFLICT = "conflict"
STATUS_NEEDS_REVIEW = "needs-review"

FLAG_BELOW_FLOOR = "below-floor"
FLAG_ABOVE_MAX = "above-max"
FLAG_MISSING_RANGE = "missing-range"
FLAG_MISSING_TIP = "missing-tip"


@dataclass(frozen=True)
class AirbnbTipDecision:
    listing_id: str
    date: str
    price_tip: Decimal | None
    currency: str | None
    status: str
    flags: list[str]
    candidate_target: Decimal | None
    range: PriceRange | None
    evidence: AirbnbPriceTipEvidence

    def as_dict(self) -> dict[str, Any]:
        return {
            "listing_id": self.listing_id,
            "date": self.date,
            "price_tip": str(self.price_tip) if self.price_tip is not None else None,
            "currency": self.currency,
            "status": self.status,
            "flags": self.flags,
            "candidate_target": str(self.candidate_target) if self.candidate_target is not None else None,
            "range": self.range.as_dict() if self.range else None,
            "evidence": {
                "date": self.evidence.date,
                "price_tip": str(self.evidence.price_tip) if self.evidence.price_tip is not None else None,
                "currency": self.evidence.currency,
                "captured_at": self.evidence.captured_at,
                "screenshot_ref": self.evidence.screenshot_ref,
                "note": self.evidence.note,
            },
        }


@dataclass(frozen=True)
class AirbnbReconciliationReport:
    listing_id: str
    decisions: list[AirbnbTipDecision]
    auto_follow_enabled: bool = False

    def as_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for decision in self.decisions:
            counts[decision.status] = counts.get(decision.status, 0) + 1
            for flag in decision.flags:
                counts[flag] = counts.get(flag, 0) + 1
        return {
            "schema_version": AIRBNB_RECONCILIATION_SCHEMA,
            "listing_id": self.listing_id,
            "auto_follow_enabled": self.auto_follow_enabled,
            "summary": {
                "total": len(self.decisions),
                "counts": counts,
            },
            "decisions": [decision.as_dict() for decision in self.decisions],
        }


def reconcile_airbnb_tips(
    evidence: Iterable[AirbnbPriceTipEvidence],
    ranges: Iterable[PriceRange],
    *,
    listing_id: str,
) -> AirbnbReconciliationReport:
    normalized_ranges = validate_price_ranges(list(ranges))
    range_index = {
        (price_range.listing_id, price_range.stay_date): price_range
        for price_range in normalized_ranges
    }
    decisions = [
        reconcile_one_tip(
            item,
            price_range=range_index.get((listing_id, parse_date(item.date, "date"))),
            listing_id=listing_id,
        )
        for item in evidence
    ]
    return AirbnbReconciliationReport(listing_id=listing_id, decisions=decisions)


def reconcile_one_tip(
    evidence: AirbnbPriceTipEvidence,
    *,
    price_range: PriceRange | None,
    listing_id: str,
) -> AirbnbTipDecision:
    flags: list[str] = []
    candidate_target = None
    if evidence.price_tip is None:
        flags.append(FLAG_MISSING_TIP)
    if price_range is None:
        flags.append(FLAG_MISSING_RANGE)
    elif evidence.price_tip is not None:
        if evidence.price_tip < price_range.local_min:
            flags.append(FLAG_BELOW_FLOOR)
        if evidence.price_tip > price_range.local_max:
            flags.append(FLAG_ABOVE_MAX)
        if not flags:
            candidate_target = evidence.price_tip

    if FLAG_BELOW_FLOOR in flags or FLAG_ABOVE_MAX in flags:
        status = STATUS_CONFLICT
    elif candidate_target is not None:
        status = STATUS_CANDIDATE_TARGET
    else:
        status = STATUS_NEEDS_REVIEW

    return AirbnbTipDecision(
        listing_id=listing_id,
        date=parse_date(evidence.date, "date").isoformat(),
        price_tip=evidence.price_tip,
        currency=evidence.currency,
        status=status,
        flags=flags,
        candidate_target=candidate_target,
        range=price_range,
        evidence=evidence,
    )


def render_airbnb_reconciliation_json(report: AirbnbReconciliationReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"


def render_airbnb_reconciliation_text(report: AirbnbReconciliationReport) -> str:
    payload = report.as_dict()
    lines = [
        "Ratelette Airbnb tip reconciliation",
        f"Listing: {report.listing_id}",
        f"Total: {payload['summary']['total']}",
        "Auto-follow enabled: no",
    ]
    for decision in report.decisions:
        flags = ",".join(decision.flags) if decision.flags else "ok"
        tip = decision.price_tip if decision.price_tip is not None else "missing"
        lines.append(f"{decision.date} tip={tip} {decision.currency or ''} [{decision.status}; {flags}]")
    return "\n".join(lines) + "\n"
