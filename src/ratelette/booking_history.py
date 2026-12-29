from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from typing import Any, Iterable

from ratelette.ranges import PriceRangeError, parse_date, parse_datetime, parse_money


BOOKING_HISTORY_SCHEMA = "ratelette.booking_history/v1"

STATUS_BOOKED = "booked"
STATUS_BLOCKED = "blocked"
STATUS_AVAILABLE = "available"
VALID_OCCUPANCY_STATUSES = {STATUS_BOOKED, STATUS_BLOCKED, STATUS_AVAILABLE}

FORBIDDEN_GUEST_COLUMNS = {
    "address",
    "email",
    "first_name",
    "guest_email",
    "guest_message",
    "guest_name",
    "guest_phone",
    "last_name",
    "message",
    "phone",
}


@dataclass(frozen=True)
class BookingHistoryRecord:
    listing_id: str
    stay_date: date
    occupancy_status: str
    currency: str
    source: str
    evidence_ref: str
    observed_at: datetime
    nights: int = 1
    adr: Decimal | None = None
    revenue: Decimal | None = None
    booking_ref: str | None = None
    channel: str | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        listing_id = require_text(self.listing_id, "listing_id")
        object.__setattr__(self, "listing_id", listing_id)
        object.__setattr__(self, "stay_date", parse_date(self.stay_date, "stay_date"))

        occupancy_status = require_text(self.occupancy_status, "occupancy_status").lower()
        if occupancy_status not in VALID_OCCUPANCY_STATUSES:
            raise ValueError(
                "occupancy_status must be one of "
                + ", ".join(sorted(VALID_OCCUPANCY_STATUSES))
            )
        object.__setattr__(self, "occupancy_status", occupancy_status)

        currency = require_text(self.currency, "currency").upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("currency must be a 3-letter code")
        object.__setattr__(self, "currency", currency)

        source = require_text(self.source, "source")
        evidence_ref = require_text(self.evidence_ref, "evidence_ref")
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "evidence_ref", evidence_ref)
        object.__setattr__(self, "observed_at", parse_datetime(self.observed_at, "observed_at"))
        object.__setattr__(self, "nights", parse_positive_int(self.nights, "nights"))

        adr = parse_optional_money(self.adr, "adr")
        revenue = parse_optional_money(self.revenue, "revenue")
        if occupancy_status == STATUS_BOOKED:
            if adr is None and revenue is None:
                raise ValueError("booked rows require adr or revenue")
            if adr is not None and adr <= 0:
                raise ValueError("adr must be positive for booked rows")
            if revenue is not None and revenue <= 0:
                raise ValueError("revenue must be positive for booked rows")
            if revenue is None:
                revenue = adr * self.nights
            if adr is None:
                adr = revenue / Decimal(self.nights)
        elif adr is not None or revenue is not None:
            raise ValueError("adr and revenue are only allowed for booked rows")
        object.__setattr__(self, "adr", adr)
        object.__setattr__(self, "revenue", revenue)

        object.__setattr__(self, "booking_ref", optional_text(self.booking_ref))
        object.__setattr__(self, "channel", optional_text(self.channel))
        object.__setattr__(self, "note", optional_text(self.note))

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["stay_date"] = self.stay_date.isoformat()
        data["observed_at"] = self.observed_at.isoformat()
        data["adr"] = str(self.adr) if self.adr is not None else None
        data["revenue"] = str(self.revenue) if self.revenue is not None else None
        return data


@dataclass(frozen=True)
class BookingHistoryImportErrorDetail:
    line: int | None
    message: str


@dataclass(frozen=True)
class BookingHistoryImportResult:
    booking_history: list[BookingHistoryRecord]
    errors: list[BookingHistoryImportErrorDetail]

    @property
    def ok(self) -> bool:
        return not self.errors


def booking_history_from_mapping(data: dict[str, Any]) -> BookingHistoryRecord:
    forbidden = sorted(FORBIDDEN_GUEST_COLUMNS & normalized_keys(data.keys()))
    if forbidden:
        raise ValueError("guest/private columns are not accepted: " + ", ".join(forbidden))
    return BookingHistoryRecord(
        listing_id=data.get("listing_id") or "",
        stay_date=data.get("stay_date") or data.get("date") or "",
        occupancy_status=data.get("occupancy_status") or data.get("status") or "",
        currency=data.get("currency") or "",
        source=data.get("source") or "",
        evidence_ref=data.get("evidence_ref") or "",
        observed_at=data.get("observed_at") or data.get("evidence_observed_at") or data.get("exported_at") or "",
        nights=data.get("nights") or 1,
        adr=data.get("adr") or data.get("nightly_adr") or data.get("avg_daily_rate"),
        revenue=data.get("revenue") or data.get("revenue_total") or data.get("total_revenue"),
        booking_ref=data.get("booking_ref") or data.get("reservation_id"),
        channel=data.get("channel"),
        note=data.get("note"),
    )


def import_booking_history_csv(text: str) -> BookingHistoryImportResult:
    reader = csv.DictReader(StringIO(text))
    if reader.fieldnames is None:
        return BookingHistoryImportResult([], [BookingHistoryImportErrorDetail(1, "CSV header is required")])

    forbidden = sorted(FORBIDDEN_GUEST_COLUMNS & normalized_keys(reader.fieldnames))
    if forbidden:
        return BookingHistoryImportResult(
            [],
            [
                BookingHistoryImportErrorDetail(
                    1,
                    "guest/private columns are not accepted: " + ", ".join(forbidden),
                )
            ],
        )

    records: list[BookingHistoryRecord] = []
    errors: list[BookingHistoryImportErrorDetail] = []
    for line_number, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        try:
            records.append(booking_history_from_mapping(row))
        except ValueError as exc:
            errors.append(BookingHistoryImportErrorDetail(line_number, str(exc)))
    return BookingHistoryImportResult(records, errors)


def import_booking_history_json(text: str) -> BookingHistoryImportResult:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return BookingHistoryImportResult([], [BookingHistoryImportErrorDetail(None, f"invalid JSON: {exc.msg}")])

    if isinstance(payload, dict):
        rows = payload.get("booking_history") or payload.get("bookings")
    else:
        rows = payload
    if not isinstance(rows, list):
        return BookingHistoryImportResult(
            [],
            [BookingHistoryImportErrorDetail(None, "JSON payload must be a list or contain booking_history")],
        )

    records: list[BookingHistoryRecord] = []
    errors: list[BookingHistoryImportErrorDetail] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            errors.append(BookingHistoryImportErrorDetail(index, "booking-history entry must be an object"))
            continue
        try:
            records.append(booking_history_from_mapping(row))
        except ValueError as exc:
            errors.append(BookingHistoryImportErrorDetail(index, str(exc)))
    return BookingHistoryImportResult(records, errors)


def summarize_booking_history(records: Iterable[BookingHistoryRecord]) -> dict[str, Any]:
    rows = list(records)
    status_nights = {status: 0 for status in sorted(VALID_OCCUPANCY_STATUSES)}
    revenue_by_currency: dict[str, Decimal] = {}
    booked_nights_by_currency: dict[str, int] = {}

    for record in rows:
        status_nights[record.occupancy_status] += record.nights
        if record.occupancy_status == STATUS_BOOKED and record.revenue is not None:
            revenue_by_currency[record.currency] = revenue_by_currency.get(record.currency, Decimal("0")) + record.revenue
            booked_nights_by_currency[record.currency] = booked_nights_by_currency.get(record.currency, 0) + record.nights

    booked_nights = status_nights[STATUS_BOOKED]
    available_nights = status_nights[STATUS_AVAILABLE]
    bookable_nights = booked_nights + available_nights
    occupancy_rate = (
        (Decimal(booked_nights) / Decimal(bookable_nights)).quantize(Decimal("0.0001"))
        if bookable_nights
        else None
    )
    adr_by_currency = {
        currency: (revenue / Decimal(booked_nights_by_currency[currency])).quantize(Decimal("0.01"))
        for currency, revenue in revenue_by_currency.items()
        if booked_nights_by_currency[currency] > 0
    }

    return {
        "schema_version": BOOKING_HISTORY_SCHEMA,
        "writes_enabled": False,
        "summary": {
            "records": len(rows),
            "total_nights": sum(status_nights.values()),
            "booked_nights": booked_nights,
            "blocked_nights": status_nights[STATUS_BLOCKED],
            "available_nights": available_nights,
            "bookable_nights": bookable_nights,
            "occupancy_rate": str(occupancy_rate) if occupancy_rate is not None else None,
            "revenue_by_currency": format_decimal_map(revenue_by_currency),
            "adr_by_currency": format_decimal_map(adr_by_currency),
        },
    }


def render_booking_history_json(records: list[BookingHistoryRecord]) -> str:
    payload = summarize_booking_history(records)
    payload["booking_history"] = [record.as_dict() for record in records]
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def render_booking_history_text(records: list[BookingHistoryRecord]) -> str:
    payload = summarize_booking_history(records)
    summary = payload["summary"]
    lines = [
        "Ratelette booking history",
        "Mode: read-only",
        "Writes enabled: no",
        f"Records: {summary['records']}",
        f"Booked nights: {summary['booked_nights']}",
        f"Available nights: {summary['available_nights']}",
        f"Blocked nights: {summary['blocked_nights']}",
        f"Occupancy rate: {summary['occupancy_rate'] or 'n/a'}",
    ]
    for currency, revenue in sorted(summary["revenue_by_currency"].items()):
        lines.append(f"Revenue {currency}: {revenue}")
    for currency, adr in sorted(summary["adr_by_currency"].items()):
        lines.append(f"ADR {currency}: {adr}")
    return "\n".join(lines) + "\n"


def parse_optional_money(value: Any, name: str) -> Decimal | None:
    text = optional_text(value)
    if text is None:
        return None
    try:
        return parse_money(text, name)
    except PriceRangeError as exc:
        raise ValueError(str(exc)) from exc


def parse_positive_int(value: Any, name: str) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if parsed <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return parsed


def format_decimal_map(values: dict[str, Decimal]) -> dict[str, str]:
    return {key: str(value) for key, value in sorted(values.items())}


def normalized_keys(keys: Iterable[Any]) -> set[str]:
    return {str(key).strip().lower() for key in keys if key is not None}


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
