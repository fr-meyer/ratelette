from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from ratelette.evidence.airbnb import parse_price_tip_csv, parse_price_tip_json
from ratelette.nowistay_refresh import availability_from_mapping, availability_from_status
from ratelette.pricelabs_refresh import price_evidence_nodes
from ratelette.ranges import parse_date, parse_datetime, parse_money


SIX_MONTH_REVIEW_SCHEMA = "ratelette.six_month_review/v1"
APPROVAL_PACKAGE_SCHEMA = "ratelette.six_month_review_approval_package/v1"

ACTION_FIXED_TIP_CANDIDATE = "fixed-tip-candidate"
ACTION_FIXED_TIP_ALREADY_SET = "fixed-tip-already-set"
ACTION_FIXED_FINAL_HOLD = "fixed-final-hold"
ACTION_MINMAX_ONLY_CANDIDATE = "minmax-only-candidate"
ACTION_HOLD = "hold"
ACTION_NO_ACTION = "no-action"

WRITE_SHAPE_FIXED_FINAL = "fixed-final"
WRITE_SHAPE_MINMAX_ONLY = "minmax-only"

FIXED_FINAL_AIRBNB_TIP_PROVENANCE_MARKERS = (
    "airbnb price-tip",
    "airbnb tip",
    "screenshot-backed",
    "screenshot tip",
    "screenshot-tip",
    "visible-tip",
    "green airbnb tip",
)
FIXED_FINAL_NO_AIRBNB_TIP_MARKERS = (
    "no airbnb tip",
    "without airbnb tip",
    "without current airbnb tip",
)


class ApprovalPackageValidationError(ValueError):
    pass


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
    override_final_price: Decimal | None = None
    override_listing_price: Decimal | None = None

    def as_dict(self) -> dict[str, Any]:
        state = {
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
        if self.override_final_price is not None:
            state["override_final_price"] = str(self.override_final_price)
        if self.override_listing_price is not None:
            state["override_listing_price"] = str(self.override_listing_price)
        return state


@dataclass(frozen=True)
class NowistayDateState:
    stay_date: date
    available: bool | None
    raw_status: str | None = None
    min_stay: int | None = None
    # Used for consistency checks only. Keep the v1 receipt shape unchanged.
    currency: str | None = None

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
    captured_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stay_date": self.stay_date.isoformat(),
            "price_tip": str(self.price_tip),
            "currency": self.currency,
            "evidence_ref": self.evidence_ref,
            "captured_at": self.captured_at.isoformat() if self.captured_at else None,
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
    conflicting_tips: tuple[AirbnbTipState, ...] = ()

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
            **({"conflicting_tips": [tip.as_dict() for tip in self.conflicting_tips]} if self.conflicting_tips else {}),
        }


@dataclass(frozen=True)
class SixMonthReview:
    listing_id: str
    property_id: str | None
    generated_at: datetime
    start_date: date
    end_date: date
    items: list[SixMonthReviewItem]
    pms: str | None = None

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
            "pms": self.pms,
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
        validate_approval_candidates(candidates)
        return {
            "schema_version": APPROVAL_PACKAGE_SCHEMA,
            "mode": "review-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "approval_required": True,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "pms": self.pms,
            "generated_at": self.generated_at.isoformat(),
            "window": {
                "start": self.start_date.isoformat(),
                "end": self.end_date.isoformat(),
            },
            "summary": {
                "fixed_tip_candidates": sum(1 for item in candidates if item.action == ACTION_FIXED_TIP_CANDIDATE),
                "minmax_only_candidates": sum(1 for item in candidates if item.action == ACTION_MINMAX_ONLY_CANDIDATE),
                "total_candidates": len(candidates),
                "fixed_final_candidates_blocked": 0,
                "clean_minmax_only_candidates": sum(
                    1 for item in candidates if item.action == ACTION_MINMAX_ONLY_CANDIDATE
                ),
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


def _pricelabs_evidence(value: Any) -> Iterable[dict[str, Any]]:
    """Visit the raw listing and calendar evidence before indexing by date."""
    if isinstance(value, list):
        for item in value:
            yield from _pricelabs_evidence(item)
    elif isinstance(value, dict):
        yield value
        yield from price_evidence_nodes(value.get("listing_prices"))
        for key in ("listing", "listing_detail", "listings", "prices",
                    "calendar", "calendar_data", "days", "dates", "date_prices",
                    "overrides", "items", "data"):
            if key in value:
                yield from _pricelabs_evidence(value[key])


def _validate_review_snapshot_scope(
    pricelabs: dict[str, Any], nowistay: dict[str, Any], *,
    listing_id: str, property_id: str | None, pms: str | None,
) -> None:
    # The date indexes discard identity. Check both envelopes and any explicit
    # row identities before a date from one property can be paired with another.
    expected = {"listing_id": listing_id, "property_id": property_id, "pms": pms}

    def check(row: dict[str, Any], provider: str, *, raw: bool = False) -> None:
        aliases = {"listingId": "listing_id", "propertyId": "property_id"}
        if raw:
            aliases["id"] = "listing_id"
        for key in (*expected, *aliases):
            if key not in row:
                continue
            field = aliases.get(key, key)
            value = row[key]
            if value is None and field == "property_id" and property_id is None:
                continue
            if raw and type(value) is int and field != "pms":
                value = str(value)
            if (not isinstance(value, str) or not value.strip() or value != value.strip()
                    or expected[field] is not None and value != expected[field]):
                raise ValueError(f"{provider} snapshot scope mismatch: {field}")
            # Optional request fields still cannot disagree across observations.
            expected[field] = value

    for provider, state in (("PriceLabs", pricelabs), ("Nowistay", nowistay)):
        if not isinstance(state, dict):
            raise ValueError(f"{provider} snapshot scope missing")
        for field, required in (("listing_id", True), ("property_id", property_id is not None),
                                ("pms", provider == "PriceLabs" and pms is not None)):
            if required and field not in state:
                raise ValueError(f"{provider} snapshot scope missing: {field}")
        check(state, provider)
        for row in state.get("items") or []:
            if isinstance(row, dict):
                check(row, provider)

    # PriceLabs overrides are read directly from the embedded provider snapshot.
    # Its listing and calendar containers may also carry raw numeric IDs.
    for row in _pricelabs_evidence(pricelabs.get("snapshot")):
        check(row, "PriceLabs", raw=True)


def build_six_month_review(
    *,
    listing_id: str,
    pricelabs_state: dict[str, Any],
    nowistay_state: dict[str, Any],
    local_ranges: Iterable[LocalRangeState],
    airbnb_tips: Iterable[AirbnbTipState] = (),
    property_id: str | None = None,
    pms: str | None = None,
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

    _validate_review_snapshot_scope(
        pricelabs_state, nowistay_state, listing_id=listing, property_id=property_id, pms=pms,
    )
    ranges_by_date = {}
    for item in local_ranges:
        if item.listing_id != listing:
            continue
        if item.stay_date in ranges_by_date:
            raise ValueError("duplicate local range date")
        if not (all(amount.is_finite() for amount in (item.local_min, item.target, item.local_max))
                and 0 <= item.local_min <= item.target <= item.local_max):
            raise ValueError("invalid local range")
        ranges_by_date[item.stay_date] = item
    tips_by_date, conflicts = _select_review_tips(airbnb_tips)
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
            conflicting_tips=conflicts.get(stay_date, ()),
        )
        for stay_date in iter_dates(start, end)
    ]
    return SixMonthReview(
        listing_id=listing,
        property_id=property_id,
        pms=require_text(pms, "pms") if pms is not None else None,
        generated_at=generated,
        start_date=start,
        end_date=end,
        items=items,
    )


def _review_currency(*values: str | None) -> str | None:
    """A missing code contributes no evidence. Never convert monetary amounts."""
    codes = set()
    for value in values:
        if value in (None, ""):
            continue
        if not isinstance(value, str):
            raise ValueError("invalid review currency")
        code = value.strip()
        if len(code) != 3 or not code.isascii() or not code.isalpha():
            raise ValueError("invalid review currency")
        codes.add(code.upper())
    if len(codes) > 1:
        raise ValueError("conflicting review currencies")
    return next(iter(codes), None)


def _currencies_agree(pricelabs, nowistay, local_range, airbnb_tip) -> bool:
    if airbnb_tip is not None and not airbnb_tip.currency:
        return False
    try:
        _review_currency(*(state.currency for state in
                           (pricelabs, nowistay, local_range, airbnb_tip) if state is not None))
    except ValueError:
        return False
    return True


def classify_review_date(
    *,
    listing_id: str,
    stay_date: date,
    pricelabs: PriceLabsDateState | None,
    nowistay: NowistayDateState | None,
    local_range: LocalRangeState | None,
    airbnb_tip: AirbnbTipState | None,
    conflicting_tips: tuple[AirbnbTipState, ...] = (),
) -> SixMonthReviewItem:
    flags: list[str] = []
    if conflicting_tips:
        return SixMonthReviewItem(
            listing_id=listing_id, stay_date=stay_date, action=ACTION_HOLD, write_shape=None,
            flags=["conflicting-airbnb-tips"], reason="conflicting-airbnb-tips", pricelabs=pricelabs,
            nowistay=nowistay, local_range=local_range, airbnb_tip=None, conflicting_tips=conflicting_tips,
        )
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

    if (nowistay.available is not True or pricelabs.effective_price is None
            or not pricelabs.effective_price.is_finite() or pricelabs.effective_price < 0):
        return held_item(
            listing_id, stay_date, pricelabs, nowistay, local_range, airbnb_tip,
            "incomplete-provider-evidence", ["incomplete-provider-evidence"],
        )
    if not _currencies_agree(pricelabs, nowistay, local_range, airbnb_tip):
        return held_item(
            listing_id, stay_date, pricelabs, nowistay, local_range, airbnb_tip,
            "incompatible-currency", ["incompatible-currency"],
        )

    if airbnb_tip is not None:
        if not airbnb_tip.price_tip.is_finite() or airbnb_tip.price_tip <= 0:
            raise ValueError("invalid Airbnb price tip")
        if (
            normalize_text(pricelabs.override_price_type) == "fixed"
            and pricelabs.override_price == airbnb_tip.price_tip
            and _populated_override_prices(pricelabs) == {airbnb_tip.price_tip}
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

    if pricelabs.effective_price is not None:
        if pricelabs.effective_price < local_range.local_min:
            flags.append("effective-price-below-local-min")
        if pricelabs.effective_price > local_range.local_max:
            flags.append("effective-price-above-local-max")

    min_matches = pricelabs.override_min_price == local_range.local_min
    max_matches = pricelabs.override_max_price == local_range.local_max
    if pricelabs_has_fixed_final_price(pricelabs):
        flags.append("existing-fixed-final-price-without-current-airbnb-tip")
        if pricelabs_reason_has_airbnb_tip_provenance(pricelabs.reason):
            flags.append("airbnb-tip-provenance-in-pricelabs-note")
            reason = "existing-fixed-final-price-hold-airbnb-tip-provenance"
        else:
            flags.append("no-airbnb-tip-provenance-in-pricelabs-note")
            reason = "existing-fixed-final-price-hold-no-airbnb-tip-provenance"
        if min_matches and max_matches:
            reason = "existing-fixed-final-minmax-range-matches-local-range"
        return SixMonthReviewItem(
            listing_id=listing_id,
            stay_date=stay_date,
            action=ACTION_FIXED_FINAL_HOLD,
            write_shape=None,
            flags=sorted(set(flags)),
            reason=reason,
            pricelabs=pricelabs,
            nowistay=nowistay,
            local_range=local_range,
            airbnb_tip=None,
        )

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


def validate_approval_candidates(candidates: list[SixMonthReviewItem]) -> None:
    for item in candidates:
        if item.conflicting_tips:
            raise ApprovalPackageValidationError("approval package blocked: conflicting Airbnb tips")
        if not _currencies_agree(item.pricelabs, item.nowistay, item.local_range, item.airbnb_tip):
            raise ApprovalPackageValidationError("approval package blocked: incompatible currency")
    minmax_candidates = [item for item in candidates if item.action == ACTION_MINMAX_ONLY_CANDIDATE]
    fixed_final_in_minmax = [
        item for item in minmax_candidates
        if item.pricelabs is not None and pricelabs_has_fixed_final_price(item.pricelabs)
    ]
    if not fixed_final_in_minmax:
        return
    fixed_dates = [item.stay_date.isoformat() for item in fixed_final_in_minmax]
    non_airbnb_provenance_dates = [
        item.stay_date.isoformat()
        for item in fixed_final_in_minmax
        if item.pricelabs is not None and not pricelabs_reason_has_airbnb_tip_provenance(item.pricelabs.reason)
    ]
    raise ApprovalPackageValidationError(
        "approval package blocked: minmax-only candidates contain existing fixed final PriceLabs overrides; "
        f"total_candidates={len(candidates)}; "
        f"minmax_candidates_total={len(minmax_candidates)}; "
        f"fixed_final_in_minmax={len(fixed_final_in_minmax)}; "
        f"clean_minmax_candidates={len(minmax_candidates) - len(fixed_final_in_minmax)}; "
        f"fixed_final_dates={fixed_dates}; "
        f"non_airbnb_tip_provenance_fixed_final_dates={non_airbnb_provenance_dates}"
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
        if isinstance(payload, dict) and payload.get("listing_id") not in (None, listing_id):
            raise ValueError("local range listing mismatch")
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
    stay_date = _review_date(row)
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


def load_airbnb_tips_file(path: str | Path, *, listing_id: str | None = None) -> list[AirbnbTipState]:
    source = Path(path).expanduser().resolve()
    text = source.read_text(encoding="utf-8")
    parse = parse_price_tip_json if source.suffix.lower() == ".json" else parse_price_tip_csv
    evidence = parse(text, listing_id=listing_id)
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
                captured_at=parse_datetime(item.captured_at, "captured_at") if item.captured_at else None,
            )
        )
    return tips


def _select_review_tips(airbnb_tips: Iterable[AirbnbTipState]):
    grouped: dict[date, list[AirbnbTipState]] = {}
    for tip in airbnb_tips:
        grouped.setdefault(tip.stay_date, []).append(tip)
    selected, conflicts = {}, {}
    for day, tips in grouped.items():
        # A trailing undated row is a documented legacy file override. Otherwise
        # compare all dated captures, including offsets representing the same instant.
        if tips[-1].captured_at is None:
            selected[day] = tips[-1]
            continue
        latest = max(t.captured_at for t in tips if t.captured_at is not None)
        tied = [t for t in tips if t.captured_at == latest]
        if len({(t.price_tip, (t.currency or "").upper(), t.evidence_ref) for t in tied}) > 1:
            conflicts[day] = tuple(tied)
        else:
            selected[day] = tied[0]
    return selected, conflicts


def _review_date(row: dict[str, Any]) -> date:
    dates = {parse_date(row[key], key) for key in ("stay_date", "date", "day")
             if row.get(key) not in (None, "")}
    if len(dates) != 1:
        raise ValueError("missing or conflicting review date")
    return dates.pop()


def _closure_reason(*values: str | None) -> str | None:
    for value in values:
        if value and (availability_from_status(value) is False or
                      any(token in value.lower() for token in ("booked", "unavailable", "blocked", "closed"))):
            return value
    return None


def merge_pricelabs_state(payload: dict[str, Any]) -> dict[date, PriceLabsDateState]:
    by_date: dict[date, PriceLabsDateState] = {}
    snapshot = payload.get("snapshot", {})
    if not isinstance(snapshot, dict):
        raise ValueError("invalid PriceLabs snapshot")
    overrides = snapshot.get("overrides")
    detail = snapshot.get("listing_detail", {})
    if not isinstance(detail, dict):
        raise ValueError("invalid PriceLabs listing detail")
    if "listings" in detail:
        listings = detail["listings"]
        if not isinstance(listings, list) or len(listings) != 1 or not isinstance(listings[0], dict):
            raise ValueError("ambiguous PriceLabs listing detail")
    # A daily price without a code may have inherited the configured default.
    # It cannot supersede the currency stated by the listing or price group.
    currency = _review_currency(payload.get("currency"), payload.get("currency_code"))
    for source in _pricelabs_evidence(snapshot):
        currency = _review_currency(currency, source.get("currency"), source.get("currency_code"))
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        stay_date = _review_date(row)
        if stay_date in by_date:
            raise ValueError("duplicate PriceLabs listing price date")
        by_date[stay_date] = PriceLabsDateState(
            stay_date=stay_date,
            currency=_review_currency(currency, row.get("currency"), row.get("currency_code")),
            effective_price=optional_money(first_present(row, ("price", "effective_price"))),
            reason=optional_text(row.get("reason")),
        )

    override_dates = set()
    for row in iter_pricelabs_override_rows(overrides):
        stay_date = _review_date(row)
        if stay_date in override_dates:
            raise ValueError("duplicate PriceLabs override date")
        override_dates.add(stay_date)
        current = by_date.get(stay_date) or PriceLabsDateState(
            stay_date=stay_date,
            currency=currency,
            effective_price=None,
        )
        reason = optional_text(row.get("reason"))
        by_date[stay_date] = PriceLabsDateState(
            stay_date=stay_date,
            currency=_review_currency(current.currency, row.get("currency"), row.get("currency_code")),
            effective_price=current.effective_price,
            override_price=optional_money(optional_text(row.get("price"))),
            override_final_price=optional_money(optional_text(row.get("final_price"))),
            override_listing_price=optional_money(optional_text(row.get("listing_price"))),
            override_price_type=optional_text(row.get("price_type")),
            override_min_price=optional_money(row.get("min_price")),
            override_max_price=optional_money(row.get("max_price")),
            reason=_closure_reason(current.reason, reason) or reason or current.reason,
            updated_at=optional_text(row.get("updated_at")),
        )
    return by_date


def iter_pricelabs_override_rows(payload: Any) -> Iterable[dict[str, Any]]:
    if payload is None:
        return
    if isinstance(payload, dict):
        containers = [payload[key] for key in ("overrides", "data", "items") if key in payload]
        if len(containers) != 1:
            raise ValueError("ambiguous PriceLabs override data")
        payload, = containers
    if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
        raise ValueError("invalid PriceLabs override data")
    yield from payload


def load_nowistay_index(payload: dict[str, Any]) -> dict[date, NowistayDateState]:
    by_date = {}
    currency = _review_currency(payload.get("currency"), payload.get("currency_code"))
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        stay_date = _review_date(row)
        if stay_date in by_date:
            raise ValueError("duplicate Nowistay date")
        raw, status = optional_text(row.get("raw_status")), optional_text(row.get("status"))
        by_date[stay_date] = NowistayDateState(
            stay_date=stay_date,
            currency=_review_currency(currency, row.get("currency"), row.get("currency_code")),
            available=False if availability_from_mapping(row) is False else optional_bool(row.get("available")),
            raw_status=_closure_reason(raw, status) or raw or status,
            min_stay=optional_int(row.get("min_stay")),
        )
    return by_date


def is_closed_or_booked(pricelabs: PriceLabsDateState, nowistay: NowistayDateState) -> bool:
    if nowistay.available is False:
        return True
    return _closure_reason(nowistay.raw_status, pricelabs.reason) is not None


def _populated_override_prices(pricelabs: PriceLabsDateState) -> set[Decimal]:
    # Match pricelabs_writer.override_row_has_fixed_final_price. A zero
    # placeholder in one field must never mask a populated sibling.
    return {
        price for price in (
            pricelabs.override_price, pricelabs.override_final_price, pricelabs.override_listing_price,
        )
        if price is not None and price != 0
    }


def pricelabs_has_fixed_final_price(pricelabs: PriceLabsDateState) -> bool:
    return bool(_populated_override_prices(pricelabs))


def pricelabs_reason_has_airbnb_tip_provenance(reason: str | None) -> bool:
    text = normalize_text(reason)
    if text is None:
        return False
    if any(marker in text for marker in FIXED_FINAL_NO_AIRBNB_TIP_MARKERS):
        return False
    return any(marker in text for marker in FIXED_FINAL_AIRBNB_TIP_PROVENANCE_MARKERS)


def write_six_month_review_package(output_dir: str | Path, review: SixMonthReview) -> dict[str, Any]:
    root = Path(output_dir).expanduser().resolve()
    review_payload = review.as_dict()
    approval_payload = review.approval_package()
    paths = {
        "review_json": str(root / "six-month-review.json"),
        "approval_package_json": str(root / "approval-package.json"),
        "markdown": str(root / "six-month-review.md"),
        "whatsapp_summary": str(root / "six-month-review-whatsapp.txt"),
    }

    # Render and validate every artifact before touching the output directory. In
    # particular, a fail-closed WhatsApp validation error must not leave fresh
    # JSON/Markdown beside a stale WhatsApp summary from an earlier package.
    rendered_outputs = {
        "review_json": json.dumps(review_payload, indent=2, sort_keys=True) + "\n",
        "approval_package_json": json.dumps(approval_payload, indent=2, sort_keys=True) + "\n",
        "markdown": render_six_month_review_text(review),
        "whatsapp_summary": render_six_month_review_whatsapp(
            review,
            approval_package_path=paths["approval_package_json"],
        ),
    }

    root.mkdir(parents=True, exist_ok=True)
    for output_name, content in rendered_outputs.items():
        Path(paths[output_name]).write_text(content, encoding="utf-8")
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


ACTION_LABELS = {
    ACTION_FIXED_TIP_CANDIDATE: "Fixed-tip candidates",
    ACTION_MINMAX_ONLY_CANDIDATE: "Min/max-only candidates",
    ACTION_FIXED_TIP_ALREADY_SET: "Tips already set",
    ACTION_FIXED_FINAL_HOLD: "Fixed-final holds",
    ACTION_HOLD: "Other holds",
    ACTION_NO_ACTION: "No action",
}

REASON_LABELS = {
    "conflicting-airbnb-tips": "Conflicting Airbnb tips at the latest capture time",
    "closed-or-booked": "Closed/booked date",
    "closed-or-booked-date-reviewed-held": "Closed/booked date",
    "existing-fixed-final-price-hold-airbnb-tip-provenance": "Existing fixed price, awaiting Airbnb-tip provenance",
    "existing-fixed-final-price-hold-no-airbnb-tip-provenance": "Existing fixed price without Airbnb-tip provenance",
    "missing-local-range": "Missing local range",
    "incompatible-currency": "Incompatible currencies in pricing evidence",
    "incomplete-provider-evidence": "Missing listing price or unconfirmed availability",
    "existing-fixed-final-minmax-range-matches-local-range": "Existing fixed price with matching min/max range",
}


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
        ACTION_FIXED_FINAL_HOLD,
        ACTION_HOLD,
        ACTION_NO_ACTION,
    ]:
        lines.append(f"{action}: {counts.get(action, 0)}")
    return "\n".join(lines) + "\n"


WHATSAPP_FIXED_CANDIDATE_LIMIT = 10
WHATSAPP_HOLD_REASON_LIMIT = 8


def render_six_month_review_whatsapp(review: SixMonthReview, *, approval_package_path: str | None = None) -> str:
    """Render a bounded, read-only summary suitable for separate WhatsApp delivery."""
    payload = review.as_dict()
    if payload.get("writes_enabled") is not False or payload.get("provider_writes_enabled") is not False:
        raise ValueError("WhatsApp summary requires writes_enabled=false and provider_writes_enabled=false")
    counts = payload["summary"]["counts"]
    fixed_candidates = [item for item in review.items if item.action == ACTION_FIXED_TIP_CANDIDATE]
    minmax_candidates = [item for item in review.items if item.action == ACTION_MINMAX_ONLY_CANDIDATE]
    held_items = [item for item in review.items if is_hold_action(item.action)]
    hold_counts = hold_reason_counts(review)

    lines = [
        "*Ratelette — Six-month review*",
        "Read-only pricing package",
        "",
        f"• KST: {format_review_datetime(review.generated_at)}",
        f"• Window: {review.start_date.isoformat()} → {review.end_date.isoformat()}",
        f"• Dates reviewed: {payload['summary']['total_dates']}",
        "",
        "*Needs approval*",
    ]
    if fixed_candidates:
        lines.append(f"• Fixed Airbnb-tip prices: {len(fixed_candidates)}")
        for item in fixed_candidates[:WHATSAPP_FIXED_CANDIDATE_LIMIT]:
            currency = item.airbnb_tip.currency if item.airbnb_tip else None
            lines.append(f"  - {item.stay_date.isoformat()}: {format_money(item.proposed_price, currency)}")
        if len(fixed_candidates) > WHATSAPP_FIXED_CANDIDATE_LIMIT:
            lines.append(
                f"  - … {len(fixed_candidates) - WHATSAPP_FIXED_CANDIDATE_LIMIT} more in the approval package"
            )
    else:
        lines.append("• Fixed Airbnb-tip prices: none")

    if minmax_candidates:
        lines.append(format_minmax_candidate_summary(minmax_candidates))
    else:
        lines.append("• Min/max-only candidates: none")

    lines.extend([
        "",
        "*Review outcome*",
        f"• Tips already set: {counts.get(ACTION_FIXED_TIP_ALREADY_SET, 0)}",
        f"• Held dates: {len(held_items)}",
        f"• No action: {counts.get(ACTION_NO_ACTION, 0)}",
    ])

    if hold_counts:
        lines.extend(["", "*Why dates are held*"])
        sorted_reasons = sorted(hold_counts.items(), key=lambda item: (-item[1], item[0]))
        for reason, count in sorted_reasons[:WHATSAPP_HOLD_REASON_LIMIT]:
            lines.append(f"• {human_reason(reason)}: {count}")
        omitted_reasons = sorted_reasons[WHATSAPP_HOLD_REASON_LIMIT:]
        if omitted_reasons:
            lines.append(
                f"• Other hold reasons: {len(omitted_reasons)} categories / "
                f"{sum(count for _reason, count in omitted_reasons)} dates; see review package"
            )

    lines.extend([
        "",
        "✅ Safety: read-only confirmed. writes_enabled=false and provider_writes_enabled=false; no provider or booking-system write was attempted.",
    ])
    if approval_package_path:
        lines.extend(["", f"Approval package: {approval_package_path}"])
    return "\n".join(lines) + "\n"


def hold_reason_counts(review: SixMonthReview) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in review.items:
        if not is_hold_action(item.action):
            continue
        counts[item.reason] = counts.get(item.reason, 0) + 1
    return counts


def is_hold_action(action: str) -> bool:
    return action == ACTION_HOLD or action.endswith("-hold")


def human_reason(reason: str) -> str:
    return REASON_LABELS.get(reason, reason.replace("-", " ").capitalize())


def format_review_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("review generated_at must include a timezone")
    value = value.astimezone(ZoneInfo("Asia/Seoul"))
    return value.strftime("%Y-%m-%d %H:%M")


def format_money(value: Decimal | None, currency: str | None) -> str:
    if value is None:
        return "n/a"
    normalized = value.normalize()
    amount = format(normalized, "f")
    if currency == "EUR":
        return f"€{amount}"
    if currency:
        return f"{amount} {currency}"
    return amount


def format_minmax_candidate_summary(candidates: list[SixMonthReviewItem]) -> str:
    if len(candidates) <= 5:
        lines = [f"• Min/max-only candidates: {len(candidates)}"]
        for item in candidates:
            currency = item.local_range.currency if item.local_range else item.pricelabs.currency if item.pricelabs else None
            lines.append(
                f"  - {item.stay_date.isoformat()}: "
                f"{format_money(item.proposed_min_price, currency)}–{format_money(item.proposed_max_price, currency)}"
            )
        return "\n".join(lines)
    first = min(item.stay_date for item in candidates)
    last = max(item.stay_date for item in candidates)
    return f"• Min/max-only candidates: {len(candidates)} dates ({first.isoformat()} → {last.isoformat()}); see approval package for exact ranges"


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
    amount = parse_money(value, "money")
    if not amount.is_finite():
        raise ValueError("review amounts must be finite")
    return amount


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
