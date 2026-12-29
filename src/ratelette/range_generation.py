from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

from ratelette.booking_history import BookingHistoryRecord, STATUS_BOOKED
from ratelette.comparison import CurrentPrice
from ratelette.evidence.airbnb import AirbnbPriceTipEvidence
from ratelette.ranges import PriceRange, parse_datetime, parse_money


GENERATED_RANGE_SCHEMA = "ratelette.generated_ranges/v1"
GENERATED_RANGE_SOURCE = "generated-evidence-v1"
DEFAULT_FLOOR_RATIO = Decimal("0.85")
DEFAULT_CEILING_RATIO = Decimal("1.20")
MONEY_QUANT = Decimal("0.01")


@dataclass(frozen=True)
class RangeEvidencePoint:
    listing_id: str
    stay_date: date
    currency: str
    price: Decimal
    source: str
    evidence_ref: str
    observed_at: datetime


@dataclass(frozen=True)
class RangeGenerationWarning:
    stay_date: str | None
    message: str


@dataclass(frozen=True)
class GeneratedRangeReport:
    ranges: list[PriceRange]
    warnings: list[RangeGenerationWarning]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": GENERATED_RANGE_SCHEMA,
            "writes_enabled": False,
            "summary": {
                "ranges": len(self.ranges),
                "warnings": len(self.warnings),
            },
            "ranges": [price_range.as_dict() for price_range in self.ranges],
            "warnings": [asdict(warning) for warning in self.warnings],
        }


def generate_ranges_from_evidence(
    *,
    listing_id: str,
    current_prices: Iterable[CurrentPrice],
    airbnb_tips: Iterable[AirbnbPriceTipEvidence],
    booking_history: Iterable[BookingHistoryRecord],
    floor_ratio: Decimal | str = DEFAULT_FLOOR_RATIO,
    ceiling_ratio: Decimal | str = DEFAULT_CEILING_RATIO,
    default_currency: str = "EUR",
) -> GeneratedRangeReport:
    floor = parse_ratio(floor_ratio, "floor_ratio")
    ceiling = parse_ratio(ceiling_ratio, "ceiling_ratio")
    if floor <= 0 or floor > 1:
        raise ValueError("floor_ratio must be greater than 0 and less than or equal to 1")
    if ceiling < 1:
        raise ValueError("ceiling_ratio must be greater than or equal to 1")

    warnings: list[RangeGenerationWarning] = []
    points = collect_current_price_points(current_prices)
    points.extend(
        collect_airbnb_tip_points(
            airbnb_tips,
            listing_id=listing_id,
            default_currency=default_currency,
            warnings=warnings,
        )
    )
    points.extend(collect_booking_history_points(booking_history))

    ranges = []
    for key, group in sorted(group_points(points).items()):
        group_listing_id, stay_date = key
        currencies = {point.currency for point in group}
        if len(currencies) != 1:
            warnings.append(
                RangeGenerationWarning(
                    stay_date=stay_date.isoformat(),
                    message=f"mixed currencies skipped: {', '.join(sorted(currencies))}",
                )
            )
            continue
        currency = next(iter(currencies))
        prices = [point.price for point in group]
        target = quantize_money(sum(prices) / Decimal(len(prices)))
        local_min = min(target, quantize_money(min(prices) * floor))
        local_max = max(target, quantize_money(max(prices) * ceiling))
        evidence_refs = sorted({point.evidence_ref for point in group if point.evidence_ref})
        ranges.append(
            PriceRange(
                listing_id=group_listing_id,
                stay_date=stay_date,
                currency=currency,
                local_min=local_min,
                target=target,
                local_max=local_max,
                source=GENERATED_RANGE_SOURCE,
                evidence_ref=";".join(evidence_refs) or f"generated:{group_listing_id}:{stay_date.isoformat()}",
                evidence_observed_at=max(point.observed_at for point in group),
                note="generated from " + ", ".join(sorted({point.source for point in group})),
            )
        )

    return GeneratedRangeReport(ranges=ranges, warnings=warnings)


def collect_current_price_points(current_prices: Iterable[CurrentPrice]) -> list[RangeEvidencePoint]:
    return [
        RangeEvidencePoint(
            listing_id=current.listing_id,
            stay_date=current.stay_date,
            currency=current.currency,
            price=current.price,
            source=f"current:{current.source}",
            evidence_ref=current.evidence_ref,
            observed_at=current.observed_at,
        )
        for current in current_prices
    ]


def collect_airbnb_tip_points(
    airbnb_tips: Iterable[AirbnbPriceTipEvidence],
    *,
    listing_id: str,
    default_currency: str,
    warnings: list[RangeGenerationWarning],
) -> list[RangeEvidencePoint]:
    points: list[RangeEvidencePoint] = []
    for tip in airbnb_tips:
        if tip.price_tip is None:
            continue
        price = parse_money(tip.price_tip, "price_tip")
        if not tip.captured_at:
            warnings.append(
                RangeGenerationWarning(
                    stay_date=tip.date,
                    message="Airbnb tip skipped because captured_at is missing",
                )
            )
            continue
        currency = (tip.currency or default_currency).strip().upper()
        try:
            stay_date = date.fromisoformat(tip.date)
        except ValueError:
            warnings.append(
                RangeGenerationWarning(
                    stay_date=tip.date,
                    message="Airbnb tip skipped because date is not an ISO date",
                )
            )
            continue
        points.append(
            RangeEvidencePoint(
                listing_id=listing_id,
                stay_date=stay_date,
                currency=currency,
                price=price,
                source="airbnb-tip",
                evidence_ref=tip.screenshot_ref or f"airbnb-tip:{tip.date}",
                observed_at=parse_datetime(tip.captured_at, "captured_at"),
            )
        )
    return points


def collect_booking_history_points(booking_history: Iterable[BookingHistoryRecord]) -> list[RangeEvidencePoint]:
    points = []
    for record in booking_history:
        if record.occupancy_status != STATUS_BOOKED or record.adr is None:
            continue
        points.append(
            RangeEvidencePoint(
                listing_id=record.listing_id,
                stay_date=record.stay_date,
                currency=record.currency,
                price=record.adr,
                source="booking-history-adr",
                evidence_ref=record.evidence_ref,
                observed_at=record.observed_at,
            )
        )
    return points


def group_points(points: Iterable[RangeEvidencePoint]) -> dict[tuple[str, date], list[RangeEvidencePoint]]:
    grouped: dict[tuple[str, date], list[RangeEvidencePoint]] = {}
    for point in points:
        grouped.setdefault((point.listing_id, point.stay_date), []).append(point)
    return grouped


def render_generated_ranges_json(report: GeneratedRangeReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"


def render_generated_ranges_text(report: GeneratedRangeReport) -> str:
    lines = [
        "Ratelette generated ranges",
        "Mode: read-only",
        "Writes enabled: no",
        f"Ranges: {len(report.ranges)}",
        f"Warnings: {len(report.warnings)}",
    ]
    for price_range in report.ranges:
        lines.append(
            f"{price_range.stay_date.isoformat()} {price_range.listing_id} "
            f"{price_range.local_min}/{price_range.target}/{price_range.local_max} "
            f"{price_range.currency}"
        )
    for warning in report.warnings:
        prefix = f"{warning.stay_date}: " if warning.stay_date else ""
        lines.append(f"warning: {prefix}{warning.message}")
    return "\n".join(lines) + "\n"


def parse_ratio(value: Decimal | str, name: str) -> Decimal:
    try:
        return parse_money(value, name)
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric") from exc


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANT)
