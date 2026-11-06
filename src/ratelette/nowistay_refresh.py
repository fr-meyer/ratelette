from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Iterable

from ratelette.comparison import CurrentPrice
from ratelette.ranges import parse_date, parse_datetime, parse_money


NOWISTAY_CURRENT_STATE_SCHEMA = "ratelette.nowistay.current_state/v1"

DATE_KEYS = ("stay_date", "date", "day")
PRICE_KEYS = ("price", "rate", "amount", "nightly_rate", "current_price", "base_price")
CURRENCY_KEYS = ("currency", "currency_code")
MIN_STAY_KEYS = ("min_stay", "minStay", "minimum_stay", "minimum_nights", "min_nights")
AVAILABILITY_KEYS = ("available", "availability", "is_available", "open")
# These public REST fields are independent restrictions, not aliases.  Any
# truthy signal closes the date even when the other flags are explicitly false.
INDEPENDENT_CLOSURE_KEYS = (
    "closed",
    "stop_sell",
    "stopSell",
    "restricted",
    "closedToArrival",
    "closedToDeparture",
)
ROW_CONTAINER_KEYS = ("calendar", "calendar_ari", "ari", "data", "items", "days", "dates", "rates")


@dataclass(frozen=True)
class NowistayStateItem:
    listing_id: str
    stay_date: str
    currency: str | None
    price: str | None
    min_stay: int | None
    available: bool | None
    source: str
    evidence_ref: str
    observed_at: str
    raw_status: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NowistayNormalizationErrorDetail:
    index: int
    message: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NowistayRefreshResult:
    listing_id: str
    property_id: str | None
    observed_at: datetime
    source: str
    evidence_ref: str
    items: list[NowistayStateItem]
    current_prices: list[CurrentPrice]
    errors: list[NowistayNormalizationErrorDetail]

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        dates = sorted(item.stay_date for item in self.items)
        return {
            "schema_version": NOWISTAY_CURRENT_STATE_SCHEMA,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "observed_at": self.observed_at.isoformat(),
            "source": self.source,
            "evidence_ref": self.evidence_ref,
            "summary": {
                "items": len(self.items),
                "current_prices": len(self.current_prices),
                "errors": len(self.errors),
                "date_window": {
                    "start": dates[0] if dates else None,
                    "end": dates[-1] if dates else None,
                },
            },
            "items": [item.as_dict() for item in self.items],
            "errors": [error.as_dict() for error in self.errors],
        }


def normalize_nowistay_current_state(
    payload: Any,
    *,
    listing_id: str,
    observed_at: str | datetime,
    property_id: str | None = None,
    default_currency: str = "EUR",
    source: str = "nowistay-local-input",
    evidence_ref: str = "nowistay-private-input",
) -> NowistayRefreshResult:
    if not listing_id.strip():
        raise ValueError("listing_id is required")
    observed = parse_datetime(observed_at, "observed_at")
    currency = normalize_currency(default_currency)
    if isinstance(payload, dict) and payload.get("currency") not in (None, ""):
        currency = normalize_currency(payload["currency"])
    rows = list(iter_calendar_rows(payload))
    items: list[NowistayStateItem] = []
    current_prices: list[CurrentPrice] = []
    errors: list[NowistayNormalizationErrorDetail] = []
    if not rows:
        errors.append(
            NowistayNormalizationErrorDetail(
                index=0,
                message="no Nowistay calendar rows found",
            )
        )

    seen_dates: set[str] = set()
    for index, row in enumerate(rows, start=1):
        try:
            item = state_item_from_mapping(
                row,
                listing_id=listing_id,
                observed_at=observed,
                property_id=property_id,
                default_currency=currency,
                source=source,
                evidence_ref=evidence_ref,
            )
            if item.stay_date in seen_dates:
                raise ValueError("duplicate Nowistay calendar date")
            seen_dates.add(item.stay_date)
        except ValueError as exc:
            errors.append(NowistayNormalizationErrorDetail(index=index, message=str(exc)))
            continue
        items.append(item)
        if item.price is not None and item.currency is not None:
            current_prices.append(
                CurrentPrice(
                    listing_id=listing_id,
                    stay_date=item.stay_date,
                    currency=item.currency,
                    price=item.price,
                    source=source,
                    evidence_ref=evidence_ref,
                    observed_at=observed,
                )
            )

    return NowistayRefreshResult(
        listing_id=listing_id,
        property_id=property_id,
        observed_at=observed,
        source=source,
        evidence_ref=evidence_ref,
        items=items,
        current_prices=current_prices,
        errors=errors,
    )


def normalize_nowistay_input_file(
    path: str | Path,
    *,
    listing_id: str,
    observed_at: str | datetime,
    property_id: str | None = None,
    default_currency: str = "EUR",
    source: str = "nowistay-local-input",
    evidence_ref: str | None = None,
) -> NowistayRefreshResult:
    source_path = Path(path).expanduser().resolve()
    try:
        payload = json.loads(source_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Nowistay input not found: {source_path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid Nowistay input JSON: {exc.msg}") from exc
    return normalize_nowistay_current_state(
        payload,
        listing_id=listing_id,
        property_id=property_id,
        observed_at=observed_at,
        default_currency=default_currency,
        source=source,
        evidence_ref=evidence_ref or source_path.name,
    )


def state_item_from_mapping(
    row: dict[str, Any],
    *,
    listing_id: str,
    observed_at: datetime,
    property_id: str | None,
    default_currency: str,
    source: str,
    evidence_ref: str,
) -> NowistayStateItem:
    stay_date = parse_date(first_present(row, DATE_KEYS), "date").isoformat()
    price_value = optional_money(first_present(row, PRICE_KEYS))
    currency = (
        normalize_currency(first_present(row, CURRENCY_KEYS) or default_currency)
        if price_value is not None
        else None
    )
    return NowistayStateItem(
        listing_id=listing_id,
        stay_date=stay_date,
        currency=currency,
        price=str(price_value) if price_value is not None else None,
        min_stay=optional_int(first_present(row, MIN_STAY_KEYS)),
        available=availability_from_mapping(row),
        source=source,
        evidence_ref=evidence_ref,
        observed_at=observed_at.isoformat(),
        raw_status=optional_text(row.get("status")),
    )


def iter_calendar_rows(payload: Any) -> Iterable[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                yield item
        return
    if not isinstance(payload, dict):
        return
    for key in ROW_CONTAINER_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield item
            return
        if isinstance(value, dict):
            yield from iter_calendar_rows(value)
            return


def render_current_prices_csv(current_prices: Iterable[CurrentPrice]) -> str:
    output = StringIO()
    fieldnames = ["listing_id", "stay_date", "currency", "price", "source", "evidence_ref", "observed_at"]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for current in current_prices:
        writer.writerow(
            {
                "listing_id": current.listing_id,
                "stay_date": current.stay_date.isoformat(),
                "currency": current.currency,
                "price": str(current.price),
                "source": current.source,
                "evidence_ref": current.evidence_ref,
                "observed_at": current.observed_at.isoformat(),
            }
        )
    return output.getvalue()


def first_present(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def optional_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def optional_money(value: Any) -> Decimal | None:
    if value in (None, "", -1, "-1"):
        return None
    return parse_money(value, "price")


def optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("min_stay must be an integer") from exc
    return parsed if parsed >= 0 else None


def availability_from_mapping(row: dict[str, Any]) -> bool | None:
    availability_signals: list[bool] = []
    for key in AVAILABILITY_KEYS:
        value = row.get(key)
        if value in (None, ""):
            continue
        parsed = normalize_bool(value)
        if parsed is not None:
            availability_signals.append(parsed)

    closure_signals: list[bool] = []
    for key in INDEPENDENT_CLOSURE_KEYS:
        value = row.get(key)
        if value in (None, ""):
            continue
        parsed = normalize_bool(value)
        if parsed is not None:
            closure_signals.append(parsed)
    if any(closure_signals):
        return False

    # A false closure flag means only that this particular restriction is not
    # active.  It must never override explicit zero inventory or otherwise act
    # as independent proof that the date is bookable.
    signals = availability_signals
    status = row.get("status")
    if status not in (None, ""):
        parsed = availability_from_status(str(status))
        if parsed is not None:
            signals.append(parsed)
    if False in signals:
        return False
    if True in signals:
        return True
    return None


def availability_from_status(value: str) -> bool | None:
    normalized = value.strip().lower().replace("_", "-")
    if normalized in {"available", "open", "bookable", "active"}:
        return True
    if normalized in {"unavailable", "closed", "blocked", "stop-sell", "stopped", "inactive"}:
        return False
    return None


def normalize_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "open", "available"}:
            return True
        if normalized in {"0", "false", "no", "n", "closed", "unavailable", "blocked"}:
            return False
    return None


def normalize_currency(value: Any) -> str:
    text = str(value or "").strip().upper()
    if len(text) != 3 or not text.isalpha():
        raise ValueError("currency must be a 3-letter code")
    return text
