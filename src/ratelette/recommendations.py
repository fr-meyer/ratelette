from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from ratelette.airbnb_reconciliation import (
    AirbnbReconciliationReport,
    AirbnbTipDecision,
    STATUS_CANDIDATE_TARGET,
    currencies_match,
    latest_tip_candidates,
)
from ratelette.comparison import (
    FLAG_ABOVE_MAX,
    FLAG_BELOW_FLOOR,
    PriceComparisonReport,
)
from ratelette.plans import ProposedPriceTarget
from ratelette.ranges import parse_date


PRICE_RECOMMENDATION_SCHEMA = "ratelette.price_recommendations/v1"

REASON_CURRENT_BELOW_LOCAL_MIN = "current-below-local-min"
REASON_CURRENT_ABOVE_LOCAL_MAX = "current-above-local-max"
REASON_AIRBNB_TIP_OBJECTIVE = "airbnb-tip-objective"
REASON_AIRBNB_TIP_COMPATIBLE = REASON_AIRBNB_TIP_OBJECTIVE


@dataclass(frozen=True)
class PriceRecommendation:
    listing_id: str
    stay_date: date
    target_price: Decimal
    reason: str
    evidence_ref: str
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "listing_id": self.listing_id,
            "stay_date": self.stay_date.isoformat(),
            "target_price": str(self.target_price),
            "reason": self.reason,
            "evidence_ref": self.evidence_ref,
            "source": self.source,
        }

    def to_proposed_target(self) -> ProposedPriceTarget:
        return ProposedPriceTarget(
            listing_id=self.listing_id,
            stay_date=self.stay_date,
            target_price=self.target_price,
            reason=self.reason,
            evidence_ref=self.evidence_ref,
        )


def build_price_recommendations(
    comparison: PriceComparisonReport,
    airbnb: AirbnbReconciliationReport | None = None,
) -> list[PriceRecommendation]:
    recommendations: dict[tuple[str, date], PriceRecommendation] = {}
    comparison_index = {
        (item.current.listing_id, item.current.stay_date): item
        for item in comparison.items
    }

    for item in comparison.items:
        price_range = item.price_range
        if price_range is None or not currencies_match(item.current.currency, price_range.currency):
            continue
        key = (item.current.listing_id, item.current.stay_date)
        if FLAG_BELOW_FLOOR in item.flags:
            recommendations[key] = PriceRecommendation(
                listing_id=item.current.listing_id,
                stay_date=item.current.stay_date,
                target_price=price_range.local_min,
                reason=REASON_CURRENT_BELOW_LOCAL_MIN,
                evidence_ref=price_range.evidence_ref,
                source="local-range",
            )
        elif FLAG_ABOVE_MAX in item.flags:
            recommendations[key] = PriceRecommendation(
                listing_id=item.current.listing_id,
                stay_date=item.current.stay_date,
                target_price=price_range.local_max,
                reason=REASON_CURRENT_ABOVE_LOCAL_MAX,
                evidence_ref=price_range.evidence_ref,
                source="local-range",
            )

    if airbnb is not None:
        grouped: dict[tuple[str, date], list[AirbnbTipDecision]] = {}
        for decision in airbnb.decisions:
            key = (decision.listing_id, parse_date(decision.date, "date"))
            grouped.setdefault(key, []).append(decision)

        for key, decisions in grouped.items():
            item = comparison_index.get(key)
            if item is None or item.price_range is None:
                continue
            # Select before checking eligibility or price equality. An older
            # objective must not survive a newer hold or an already-matched tip.
            latest = latest_tip_candidates(decisions, evidence=lambda row: row.evidence)
            if len(latest) != 1:
                recommendations.pop(key, None)
                continue
            decision = latest[0]
            if decision.price_tip is None:
                continue
            recommendations.pop(key, None)
            if (
                decision.status != STATUS_CANDIDATE_TARGET
                or decision.candidate_target is None
                or not currencies_match(decision.currency, item.current.currency, item.price_range.currency)
                or item.current.price == decision.candidate_target
            ):
                continue
            evidence_ref = decision.evidence.screenshot_ref or f"airbnb-tip:{decision.date}"
            recommendations[key] = PriceRecommendation(
                listing_id=decision.listing_id,
                stay_date=item.current.stay_date,
                target_price=decision.candidate_target,
                reason=REASON_AIRBNB_TIP_OBJECTIVE,
                evidence_ref=evidence_ref,
                source="airbnb-tip",
            )

    return sorted(recommendations.values(), key=lambda item: (item.stay_date, item.listing_id))


def recommendations_to_proposed_targets(
    recommendations: list[PriceRecommendation],
) -> list[ProposedPriceTarget]:
    return [recommendation.to_proposed_target() for recommendation in recommendations]


def render_recommendations_json(recommendations: list[PriceRecommendation]) -> str:
    return json.dumps(
        {
            "schema_version": PRICE_RECOMMENDATION_SCHEMA,
            "summary": {"total": len(recommendations)},
            "recommendations": [recommendation.as_dict() for recommendation in recommendations],
        },
        indent=2,
        sort_keys=True,
    ) + "\n"
