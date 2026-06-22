from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

from ratelette.ranges import (
    PriceRange,
    parse_date,
    parse_datetime,
    parse_money,
    parse_reference_date,
    validate_price_ranges,
)


PRICE_COMPARISON_SCHEMA = "ratelette.price_comparison/v1"

FLAG_BELOW_FLOOR = "below-floor"
FLAG_ABOVE_MAX = "above-max"
FLAG_MISSING_RANGE = "missing-range"
FLAG_STALE_EVIDENCE = "stale-evidence"
FLAG_CURRENCY_MISMATCH = "currency-mismatch"


@dataclass(frozen=True)
class CurrentPrice:
    listing_id: str
    stay_date: date
    currency: str
    price: Decimal
    source: str
    evidence_ref: str
    observed_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "stay_date", parse_date(self.stay_date, "stay_date"))
        object.__setattr__(self, "currency", str(self.currency).strip().upper())
        object.__setattr__(self, "price", parse_money(self.price, "price"))
        object.__setattr__(self, "observed_at", parse_datetime(self.observed_at, "observed_at"))

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["stay_date"] = self.stay_date.isoformat()
        data["price"] = str(self.price)
        data["observed_at"] = self.observed_at.isoformat()
        return data


@dataclass(frozen=True)
class PriceComparisonItem:
    current: CurrentPrice
    price_range: PriceRange | None
    flags: list[str]

    @property
    def status(self) -> str:
        return "ok" if not self.flags else "attention"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "flags": self.flags,
            "current": self.current.as_dict(),
            "range": self.price_range.as_dict() if self.price_range else None,
        }


@dataclass(frozen=True)
class PriceComparisonReport:
    items: list[PriceComparisonItem]

    def as_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for item in self.items:
            if not item.flags:
                counts["ok"] = counts.get("ok", 0) + 1
            for flag in item.flags:
                counts[flag] = counts.get(flag, 0) + 1
        return {
            "schema_version": PRICE_COMPARISON_SCHEMA,
            "summary": {
                "total": len(self.items),
                "attention": sum(1 for item in self.items if item.flags),
                "counts": counts,
            },
            "items": [item.as_dict() for item in self.items],
        }


def current_price_from_mapping(data: dict[str, Any]) -> CurrentPrice:
    return CurrentPrice(
        listing_id=data.get("listing_id") or "",
        stay_date=data.get("stay_date") or data.get("date") or "",
        currency=data.get("currency") or "",
        price=data.get("price") or data.get("current_price"),
        source=data.get("source") or "",
        evidence_ref=data.get("evidence_ref") or "",
        observed_at=data.get("observed_at") or data.get("evidence_observed_at") or "",
    )


def compare_prices(
    current_prices: Iterable[CurrentPrice | dict[str, Any]],
    ranges: Iterable[PriceRange],
    *,
    reference_date: date | datetime | str | None = None,
    max_evidence_age_days: int | None = None,
) -> PriceComparisonReport:
    normalized_ranges = validate_price_ranges(
        list(ranges),
        reference_date=reference_date,
        max_evidence_age_days=max_evidence_age_days,
    )
    range_index = {
        (price_range.listing_id, price_range.stay_date): price_range
        for price_range in normalized_ranges
    }
    normalized_prices = [
        item if isinstance(item, CurrentPrice) else current_price_from_mapping(item)
        for item in current_prices
    ]

    ref_date = parse_reference_date(reference_date)
    items = [
        compare_one_price(
            current,
            range_index.get((current.listing_id, current.stay_date)),
            reference_date=ref_date,
            max_evidence_age_days=max_evidence_age_days,
        )
        for current in normalized_prices
    ]
    return PriceComparisonReport(items)


def compare_one_price(
    current: CurrentPrice,
    price_range: PriceRange | None,
    *,
    reference_date: date,
    max_evidence_age_days: int | None,
) -> PriceComparisonItem:
    flags: list[str] = []
    if price_range is None:
        flags.append(FLAG_MISSING_RANGE)
    else:
        if current.currency != price_range.currency:
            flags.append(FLAG_CURRENCY_MISMATCH)
        if current.price < price_range.local_min:
            flags.append(FLAG_BELOW_FLOOR)
        if current.price > price_range.local_max:
            flags.append(FLAG_ABOVE_MAX)
        if max_evidence_age_days is not None and (
            is_stale(current.observed_at.date(), reference_date, max_evidence_age_days)
            or is_stale(price_range.evidence_observed_at.date(), reference_date, max_evidence_age_days)
        ):
            flags.append(FLAG_STALE_EVIDENCE)
    return PriceComparisonItem(current=current, price_range=price_range, flags=flags)


def is_stale(observed_date: date, reference_date: date, max_age_days: int) -> bool:
    return observed_date < reference_date - timedelta(days=max_age_days)


def render_price_comparison_text(report: PriceComparisonReport) -> str:
    payload = report.as_dict()
    lines = [
        "Ratelette price comparison",
        f"Total: {payload['summary']['total']}",
        f"Attention: {payload['summary']['attention']}",
    ]
    for item in report.items:
        flags = ",".join(item.flags) if item.flags else "ok"
        current = item.current
        lines.append(
            f"{current.stay_date.isoformat()} {current.listing_id} "
            f"{current.price} {current.currency} [{flags}]"
        )
    return "\n".join(lines) + "\n"


def render_price_comparison_json(report: PriceComparisonReport) -> str:
    return json.dumps(report.as_dict(), indent=2, sort_keys=True) + "\n"
