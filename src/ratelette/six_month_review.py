from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Iterable

from ratelette.evidence.airbnb import parse_price_tip_csv, parse_price_tip_json
from ratelette.ranges import parse_date, parse_datetime, parse_money


SIX_MONTH_REVIEW_SCHEMA = "ratelette.six_month_review/v1"
APPROVAL_PACKAGE_SCHEMA = "ratelette.six_month_review_approval_package/v1"

ACTION_FIXED_TIP_CANDIDATE = "fixed-tip-candidate"
ACTION_FIXED_TIP_ALREADY_SET = "fixed-tip-already-set"
ACTION_MINMAX_ONLY_CANDIDATE = "minmax-only-candidate"
ACTION_HOLD = "hold"
ACTION_NO_ACTION = "no-action"

WRITE_SHAPE_FIXED_FINAL = "fixed-final"
WRITE_SHAPE_MINMAX_ONLY = "minmax-only"


@dataclass(frozen=True)
class LocalRangeState:
    listing_id: str
    stay_date: date
    currency: str
    local_min: Decimal
    target: Decimal
    local_max: Decimal
    evidence_ref: str
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "listing_id": self.listing_id,
            "stay_date": self.stay_date.isoformat(),
            "currency": self.currency,
            "local_min": str(self.local_min),
            "target": str(self.target),
            "local_max": str(self.local_max),
            "evidence_ref": self.evidence_ref,
            "source": self.source,
        }


@dataclass(frozen=True)
class PriceLabsDateState:
    stay_date: date
    currency: str | None
    effective_price: Decimal | None
    override_price: Decimal | None = None
    override_price_type: str | None = None
    override_min_price: Decimal | None = None
    override_max_price: Decimal | None = None
    reason: str | None = None
    updated_at: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stay_date": self.stay_date.isoformat(),
            "currency": self.currency,
            "effective_price": str(self.effective_price) if self.effective_price is not None else None,
            "override_price": str(self.override_price) if self.override_price is not None else None,
            "override_price_type": self.override_price_type,
            "override_min_price": str(self.override_min_price) if self.override_min_price is not None else None,
            "override_max_price": str(self.override_max_price) if self.override_max_price is not None else None,
            "reason": self.reason,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class NowistayDateState:
    stay_date: date
    available: bool | None
    raw_status: str | None = None
    min_stay: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stay_date": self.stay_date.isoformat(),
            "available": self.available,
            "raw_status": self.raw_status,
            "min_stay": self.min_stay,
        }


@dataclass(frozen=True)
class AirbnbTipState:
    stay_date: date
    price_tip: Decimal
    currency: str | None
    evidence_ref: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "stay_date": self.stay_date.isoformat(),
            "price_tip": str(self.price_tip),
            "currency": self.currency,
            "evidence_ref": self.evidence_ref,
        }


@dataclass(frozen=True)
class SixMonthReviewItem:
    listing_id: str
    stay_date: date
    action: str
    write_shape: str | None
    flags: list[str]
    reason: str
    pricelabs: PriceLabsDateState | None
    nowistay: NowistayDateState | None
    local_range: LocalRangeState | None
    airbnb_tip: AirbnbTipState | None
    proposed_price: Decimal | None = None
    proposed_min_price: Decimal | None = None
    proposed_max_price: Decimal | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "listing_id": self.listing_id,
            "stay_date": self.stay_date.isoformat(),
            "action": self.action,
            "write_shape": self.write_shape,
            "flags": self.flags,
            "reason": self.reason,
            "proposed_price": str(self.proposed_price) if self.proposed_price is not None else None,
            "proposed_min_price": str(self.proposed_min_price) if self.proposed_min_price is not None else None,
            "proposed_max_price": str(self.proposed_max_price) if self.proposed_max_price is not None else None,
            "pricelabs": self.pricelabs.as_dict() if self.pricelabs else None,
            "nowistay": self.nowistay.as_dict() if self.nowistay else None,
            "local_range": self.local_range.as_dict() if self.local_range else None,
            "airbnb_tip": self.airbnb_tip.as_dict() if self.airbnb_tip else None,
        }


@dataclass(frozen=True)
class SixMonthReview:
    listing_id: str
    property_id: str | None
    generated_at: datetime
    start_date: date
    end_date: date
    items: list[SixMonthReviewItem]

    def as_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for item in self.items:
            counts[item.action] = counts.get(item.action, 0) + 1
        return {
            "schema_version": SIX_MONTH_REVIEW_SCHEMA,
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "approval_required_for_writes": True,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "generated_at": self.generated_at.isoformat(),
            "window": {
                "start": self.start_date.isoformat(),
                "end": self.end_date.isoformat(),
            },
            "summary": {
                "total_dates": len(self.items),
                "counts": counts,
                "approval_candidate_dates": sum(
                    1
                    for item in self.items
                    if item.action in {ACTION_FIXED_TIP_CANDIDATE, ACTION_MINMAX_ONLY_CANDIDATE}
                ),
            },
            "items": [item.as_dict() for item in self.items],
        }

    def approval_package(self) -> dict[str, Any]:
        candidates = [
            item for item in self.items
            if item.action in {ACTION_FIXED_TIP_CANDIDATE, ACTION_MINMAX_ONLY_CANDIDATE}
        ]
        return {
            "schema_version": APPROVAL_PACKAGE_SCHEMA,
            "mode": "review-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "approval_required": True,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "generated_at": self.generated_at.isoformat(),
            "window": {
                "start": self.start_date.isoformat(),
                "end": self.end_date.isoformat(),
            },
            "summary": {
                "fixed_tip_candidates": sum(1 for item in candidates if item.action == ACTION_FIXED_TIP_CANDIDATE),
                "minmax_only_candidates": sum(1 for item in candidates if item.action == ACTION_MINMAX_ONLY_CANDIDATE),
                "total_candidates": len(candidates),
            },
            "approval_boundary": {
                "requires_exact_dates": True,
                "fixed_tip_writes_require_airbnb_tip": True,
                "no_tip_writes_are_minmax_only": True,
                "forbidden_actions": [
                    "Nowistay writes",
                    "Airbnb direct writes",
                    "availability changes",
                    "min-stay changes",
                    "stop-sell changes",
                    "CTA/CTD changes",
                    "restriction changes",
                    "booking changes",
                    "guest messaging",
                ],
            },
            "candidates": [item.as_dict() for item in candidates],
        }


def build_six_month_review(
    *,
    listing_id: str,
    pricelabs_state: dict[str, Any],
    nowistay_state: dict[str, Any],
    local_ranges: Iterable[LocalRangeState],
    airbnb_tips: Iterable[AirbnbTipState] = (),
    property_id: str | None = None,
    start_date: date | str | None = None,
    end_date: date | str | None = None,
    months: int = 6,
    generated_at: datetime | str | None = None,
) -> SixMonthReview:
    listing = require_text(listing_id, "listing_id")
    generated = parse_datetime(generated_at, "generated_at") if generated_at else datetime.now(timezone.utc)
    start = parse_date(start_date, "start_date") if start_date else generated.date()
    end = parse_date(end_date, "end_date") if end_date else add_months(start, months)
    if end < start:
        raise ValueError("end_date must be on or after start_date")

    ranges_by_date = {item.stay_date: item for item in local_ranges if item.listing_id == listing}
    tips_by_date = {item.stay_date: item for item in airbnb_tips}
    pricelabs_by_date = merge_pricelabs_state(pricelabs_state)
    nowistay_by_date = load_nowistay_index(nowistay_state)

    items = [
        classify_review_date(
            listing_id=listing,
            stay_date=stay_date,
            pricelabs=pricelabs_by_date.get(stay_date),
            nowistay=nowistay_by_date.get(stay_date),
            local_range=ranges_by_date.get(stay_date),
            airbnb_tip=tips_by_date.get(stay_date),
        )
        for stay_date in iter_dates(start, end)
    ]
    return SixMonthReview(
        listing_id=listing,
        property_id=property_id,
        generated_at=generated,
        start_date=start,
        end_date=end,
        items=items,
    )


def classify_review_date(
    *,
    listing_id: str,
    stay_date: date,
    pricelabs: PriceLabsDateState | None,
    nowistay: NowistayDateState | None,
    local_range: LocalRangeState | None,
    airbnb_tip: AirbnbTipState | None,
) -> SixMonthReviewItem:
    flags: list[str] = []
    if pricelabs is None:
        return held_item(
            listing_id,
            stay_date,
            pricelabs,
            nowistay,
            local_range,
            airbnb_tip,
            "missing-pricelabs-state",
            ["missing-pricelabs-state"],
        )
    if nowistay is None:
        return held_item(
            listing_id,
            stay_date,
            pricelabs,
            nowistay,
            local_range,
            airbnb_tip,
            "missing-nowistay-state",
            ["missing-nowistay-state"],
        )
    if is_closed_or_booked(pricelabs, nowistay):
        return held_item(
            listing_id,
            stay_date,
            pricelabs,
            nowistay,
            local_range,
            airbnb_tip,
            "closed-or-booked-date-reviewed-held",
            ["closed-or-booked"],
        )

    if airbnb_tip is not None:
        if (
            pricelabs.override_price is not None
            and pricelabs.override_price == airbnb_tip.price_tip
            and normalize_text(pricelabs.override_price_type) == "fixed"
        ):
            return SixMonthReviewItem(
                listing_id=listing_id,
                stay_date=stay_date,
                action=ACTION_FIXED_TIP_ALREADY_SET,
                write_shape=None,
                flags=[],
                reason="airbnb-tip-already-set-as-fixed-price",
                pricelabs=pricelabs,
                nowistay=nowistay,
                local_range=local_range,
                airbnb_tip=airbnb_tip,
            )
        if local_range is None:
            flags.append("missing-local-range")
        proposed_min = local_range.local_min if local_range else None
        proposed_max = local_range.local_max if local_range else None
        if proposed_min is not None and airbnb_tip.price_tip < proposed_min:
            flags.append("below-local-min")
            proposed_min = airbnb_tip.price_tip
        if proposed_max is not None and airbnb_tip.price_tip > proposed_max:
            flags.append("above-local-max")
            proposed_max = airbnb_tip.price_tip
        return SixMonthReviewItem(
            listing_id=listing_id,
            stay_date=stay_date,
            action=ACTION_FIXED_TIP_CANDIDATE,
            write_shape=WRITE_SHAPE_FIXED_FINAL,
            flags=sorted(set(flags)),
            reason="airbnb-tip-fixed-price-candidate",
            pricelabs=pricelabs,
            nowistay=nowistay,
            local_range=local_range,
            airbnb_tip=airbnb_tip,
            proposed_price=airbnb_tip.price_tip,
            proposed_min_price=proposed_min,
            proposed_max_price=proposed_max,
        )

    if local_range is None:
        return held_item(
            listing_id,
            stay_date,
            pricelabs,
            nowistay,
            local_range,
            airbnb_tip,
            "missing-local-range",
            ["missing-local-range"],
        )

    if pricelabs.override_price is not None and normalize_text(pricelabs.override_price_type) == "fixed":
        flags.append("existing-fixed-final-price-without-current-airbnb-tip")
    if pricelabs.effective_price is not None:
        if pricelabs.effective_price < local_range.local_min:
            flags.append("effective-price-below-local-min")
        if pricelabs.effective_price > local_range.local_max:
            flags.append("effective-price-above-local-max")

    min_matches = pricelabs.override_min_price == local_range.local_min
    max_matches = pricelabs.override_max_price == local_range.local_max
    if not (min_matches and max_matches):
        return SixMonthReviewItem(
            listing_id=listing_id,
            stay_date=stay_date,
            action=ACTION_MINMAX_ONLY_CANDIDATE,
            write_shape=WRITE_SHAPE_MINMAX_ONLY,
            flags=sorted(set(flags)),
            reason="no-airbnb-tip-review-minmax-only",
            pricelabs=pricelabs,
            nowistay=nowistay,
            local_range=local_range,
            airbnb_tip=None,
            proposed_min_price=local_range.local_min,
            proposed_max_price=local_range.local_max,
        )

    return SixMonthReviewItem(
        listing_id=listing_id,
        stay_date=stay_date,
        action=ACTION_NO_ACTION,
        write_shape=None,
        flags=sorted(set(flags)),
        reason="current-minmax-range-matches-local-range",
        pricelabs=pricelabs,
        nowistay=nowistay,
        local_range=local_range,
        airbnb_tip=None,
    )


def held_item(
    listing_id: str,
    stay_date: date,
    pricelabs: PriceLabsDateState | None,
    nowistay: NowistayDateState | None,
    local_range: LocalRangeState | None,
    airbnb_tip: AirbnbTipState | None,
    reason: str,
    flags: list[str],
) -> SixMonthReviewItem:
    return SixMonthReviewItem(
        listing_id=listing_id,
        stay_date=stay_date,
        action=ACTION_HOLD,
        write_shape=None,
        flags=flags,
        reason=reason,
        pricelabs=pricelabs,
        nowistay=nowistay,
        local_range=local_range,
        airbnb_tip=airbnb_tip,
    )


def load_pricelabs_state_file(path: str | Path) -> dict[str, Any]:
    return load_json_object(path, "PriceLabs state")


def load_nowistay_state_file(path: str | Path) -> dict[str, Any]:
    return load_json_object(path, "Nowistay state")


def load_json_object(path: str | Path, label: str) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"{label} not found: {source}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {label} JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} must be a JSON object")
    return payload


def load_local_ranges_file(path: str | Path, *, listing_id: str, default_currency: str = "EUR") -> list[LocalRangeState]:
    source = Path(path).expanduser().resolve()
    text = source.read_text(encoding="utf-8")
    if source.suffix.lower() == ".json":
        payload = json.loads(text)
        rows = payload.get("ranges") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ValueError("range JSON must be a list or contain ranges")
        return [
            local_range_from_mapping(row, listing_id=listing_id, default_currency=default_currency, evidence_ref=str(source))
            for row in rows
            if isinstance(row, dict)
        ]

    reader = csv.DictReader(StringIO(text))
    if reader.fieldnames is None:
        raise ValueError("range CSV header is required")
    ranges = []
    for line_number, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        try:
            ranges.append(
                local_range_from_mapping(
                    row,
                    listing_id=listing_id,
                    default_currency=default_currency,
                    evidence_ref=f"{source}#L{line_number}",
                )
            )
        except ValueError as exc:
            raise ValueError(f"range CSV line {line_number}: {exc}") from exc
    return ranges


def local_range_from_mapping(
    row: dict[str, Any],
    *,
    listing_id: str,
    default_currency: str,
    evidence_ref: str,
) -> LocalRangeState:
    stay_date = parse_date(first_present(row, ("stay_date", "date")), "date")
    local_min = parse_money(
        first_present(row, ("local_min", "proposed_local_min_eur", "suggested_local_min_eur")),
        "local_min",
    )
    target = parse_money(
        first_present(row, ("target", "proposed_target_eur", "model_target_eur")),
        "target",
    )
    local_max = parse_money(
        first_present(row, ("local_max", "proposed_high_eur", "soft_max_eur", "proposed_ceiling_watch_eur")),
        "local_max",
    )
    return LocalRangeState(
        listing_id=optional_text(row.get("listing_id")) or listing_id,
        stay_date=stay_date,
        currency=(optional_text(row.get("currency")) or default_currency).upper(),
        local_min=local_min,
        target=target,
        local_max=local_max,
        evidence_ref=optional_text(row.get("evidence_ref")) or evidence_ref,
        source=optional_text(row.get("source")) or "local-range",
    )


def load_airbnb_tips_file(path: str | Path) -> list[AirbnbTipState]:
    source = Path(path).expanduser().resolve()
    text = source.read_text(encoding="utf-8")
    evidence = parse_price_tip_json(text) if source.suffix.lower() == ".json" else parse_price_tip_csv(text)
    tips = []
    for item in evidence:
        if item.price_tip is None:
            continue
        tips.append(
            AirbnbTipState(
                stay_date=parse_date(item.date, "date"),
                price_tip=item.price_tip,
                currency=item.currency,
                evidence_ref=item.screenshot_ref or f"{source}#{item.date}",
            )
        )
    return tips


def merge_pricelabs_state(payload: dict[str, Any]) -> dict[date, PriceLabsDateState]:
    by_date: dict[date, PriceLabsDateState] = {}
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        stay_date = parse_date(first_present(row, ("stay_date", "date")), "stay_date")
        by_date[stay_date] = PriceLabsDateState(
            stay_date=stay_date,
            currency=optional_text(row.get("currency")),
            effective_price=optional_money(row.get("price") or row.get("effective_price")),
            reason=optional_text(row.get("reason")),
        )

    for row in iter_pricelabs_override_rows(payload.get("snapshot", {}).get("overrides")):
        stay_date = parse_date(first_present(row, ("stay_date", "date")), "date")
        current = by_date.get(stay_date) or PriceLabsDateState(
            stay_date=stay_date,
            currency=optional_text(row.get("currency")),
            effective_price=None,
        )
        by_date[stay_date] = PriceLabsDateState(
            stay_date=stay_date,
            currency=optional_text(row.get("currency")) or current.currency,
            effective_price=current.effective_price,
            override_price=optional_money(row.get("price")),
            override_price_type=optional_text(row.get("price_type")),
            override_min_price=optional_money(row.get("min_price")),
            override_max_price=optional_money(row.get("max_price")),
            reason=optional_text(row.get("reason")) or current.reason,
            updated_at=optional_text(row.get("updated_at")),
        )
    return by_date


def iter_pricelabs_override_rows(payload: Any) -> Iterable[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                yield item
        return
    if not isinstance(payload, dict):
        return
    rows = payload.get("overrides") or payload.get("data") or payload.get("items")
    if isinstance(rows, list):
        for item in rows:
            if isinstance(item, dict):
                yield item


def load_nowistay_index(payload: dict[str, Any]) -> dict[date, NowistayDateState]:
    by_date = {}
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        stay_date = parse_date(first_present(row, ("stay_date", "date")), "stay_date")
        by_date[stay_date] = NowistayDateState(
            stay_date=stay_date,
            available=optional_bool(row.get("available")),
            raw_status=optional_text(row.get("raw_status") or row.get("status")),
            min_stay=optional_int(row.get("min_stay")),
        )
    return by_date


def is_closed_or_booked(pricelabs: PriceLabsDateState, nowistay: NowistayDateState) -> bool:
    if nowistay.available is False:
        return True
    status_text = " ".join(
        text for text in [
            nowistay.raw_status,
            pricelabs.reason,
        ]
        if text
    ).lower()
    return any(token in status_text for token in ("booked", "unavailable", "blocked", "closed"))


def write_six_month_review_package(output_dir: str | Path, review: SixMonthReview) -> dict[str, Any]:
    root = Path(output_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    review_payload = review.as_dict()
    approval_payload = review.approval_package()
    paths = {
        "review_json": str(root / "six-month-review.json"),
        "approval_package_json": str(root / "approval-package.json"),
        "markdown": str(root / "six-month-review.md"),
    }
    Path(paths["review_json"]).write_text(json.dumps(review_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    Path(paths["approval_package_json"]).write_text(
        json.dumps(approval_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    Path(paths["markdown"]).write_text(render_six_month_review_text(review), encoding="utf-8")
    return {
        **review_payload,
        "outputs": paths,
        "approval_package": {
            "schema_version": approval_payload["schema_version"],
            "summary": approval_payload["summary"],
            "path": paths["approval_package_json"],
        },
    }


def render_six_month_review_json(review: SixMonthReview) -> str:
    return json.dumps(review.as_dict(), indent=2, sort_keys=True) + "\n"


def render_six_month_review_text(review: SixMonthReview) -> str:
    payload = review.as_dict()
    counts = payload["summary"]["counts"]
    lines = [
        "Ratelette six-month review",
        "Mode: read-only",
        "Writes enabled: no",
        f"Listing: {review.listing_id}",
        f"Window: {review.start_date.isoformat()} to {review.end_date.isoformat()}",
        f"Dates reviewed: {payload['summary']['total_dates']}",
    ]
    for action in [
        ACTION_FIXED_TIP_CANDIDATE,
        ACTION_MINMAX_ONLY_CANDIDATE,
        ACTION_FIXED_TIP_ALREADY_SET,
        ACTION_HOLD,
        ACTION_NO_ACTION,
    ]:
        lines.append(f"{action}: {counts.get(action, 0)}")
    return "\n".join(lines) + "\n"


def add_months(value: date, months: int) -> date:
    if months < 0:
        raise ValueError("months must be non-negative")
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, days_in_month(year, month))
    return date(year, month, day)


def days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    first_next = date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
    return (first_next - date(year, month, 1)).days


def iter_dates(start: date, end: date) -> Iterable[date]:
    ordinal = start.toordinal()
    end_ordinal = end.toordinal()
    while ordinal <= end_ordinal:
        yield date.fromordinal(ordinal)
        ordinal += 1


def first_present(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def require_text(value: Any, name: str) -> str:
    text = optional_text(value)
    if text is None:
        raise ValueError(f"{name} is required")
    return text


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_text(value: Any) -> str | None:
    text = optional_text(value)
    return text.lower() if text is not None else None


def optional_money(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    return parse_money(value, "money")


def optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def optional_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "open", "available"}:
        return True
    if text in {"false", "0", "no", "closed", "blocked", "unavailable"}:
        return False
    return None
