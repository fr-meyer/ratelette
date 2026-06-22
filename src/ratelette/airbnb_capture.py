from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from io import StringIO
from typing import Any, Iterable

from ratelette.ranges import parse_date, parse_datetime


AIRBNB_CAPTURE_WORKFLOW_SCHEMA = "ratelette.airbnb.capture_workflow/v1"


@dataclass(frozen=True)
class AirbnbCaptureRow:
    date: str
    price_tip: str | None
    currency: str
    captured_at: str
    screenshot_ref: str | None
    note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AirbnbCaptureWorkflow:
    listing_id: str
    property_id: str | None
    created_at: str
    currency: str
    mode: str
    writes_enabled: bool
    rows: list[AirbnbCaptureRow]
    screenshot_prefix: str | None
    evidence_ref: str

    def as_dict(self) -> dict[str, Any]:
        dates = sorted(row.date for row in self.rows)
        return {
            "schema_version": AIRBNB_CAPTURE_WORKFLOW_SCHEMA,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "created_at": self.created_at,
            "currency": self.currency,
            "mode": self.mode,
            "writes_enabled": self.writes_enabled,
            "source": "airbnb",
            "evidence_ref": self.evidence_ref,
            "summary": {
                "dates": len(self.rows),
                "date_window": {
                    "start": dates[0] if dates else None,
                    "end": dates[-1] if dates else None,
                },
                "screenshots_required": False,
            },
            "capture_rules": {
                "manual_or_browser_produced_only": True,
                "browser_automation_enabled": False,
                "ocr_enabled": False,
                "provider_writes_enabled": False,
                "screenshot_files_stored_in_git": False,
            },
            "screenshot_prefix": self.screenshot_prefix,
            "rows": [row.as_dict() for row in self.rows],
        }


def build_airbnb_capture_workflow(
    *,
    listing_id: str,
    observed_at: str,
    dates: Iterable[str] = (),
    start_date: str | None = None,
    end_date: str | None = None,
    property_id: str | None = None,
    currency: str = "EUR",
    screenshot_prefix: str | None = "screenshots/airbnb",
    evidence_ref: str = "airbnb-capture-workflow",
) -> AirbnbCaptureWorkflow:
    if not listing_id.strip():
        raise ValueError("listing_id is required")
    created_at = parse_datetime(observed_at, "observed_at").isoformat()
    normalized_currency = normalize_currency(currency)
    capture_dates = expand_capture_dates(dates=dates, start_date=start_date, end_date=end_date)
    if not capture_dates:
        raise ValueError("at least one --date or a --start-date/--end-date window is required")
    rows = [
        AirbnbCaptureRow(
            date=item.isoformat(),
            price_tip=None,
            currency=normalized_currency,
            captured_at=created_at,
            screenshot_ref=screenshot_ref_for_date(screenshot_prefix, item),
            note=None,
        )
        for item in capture_dates
    ]
    return AirbnbCaptureWorkflow(
        listing_id=listing_id,
        property_id=property_id,
        created_at=created_at,
        currency=normalized_currency,
        mode="read-only",
        writes_enabled=False,
        rows=rows,
        screenshot_prefix=screenshot_prefix,
        evidence_ref=evidence_ref,
    )


def expand_capture_dates(
    *,
    dates: Iterable[str] = (),
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[date]:
    explicit = {parse_date(item, "date") for item in dates if str(item).strip()}
    if bool(start_date) != bool(end_date):
        raise ValueError("--start-date and --end-date must be provided together")
    if start_date and end_date:
        start = parse_date(start_date, "start_date")
        end = parse_date(end_date, "end_date")
        if end < start:
            raise ValueError("end_date must be on or after start_date")
        current = start
        while current <= end:
            explicit.add(current)
            current += timedelta(days=1)
    return sorted(explicit)


def render_airbnb_capture_csv(workflow: AirbnbCaptureWorkflow) -> str:
    output = StringIO()
    fieldnames = ["date", "price_tip", "currency", "captured_at", "screenshot_ref", "note"]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in workflow.rows:
        writer.writerow(
            {
                "date": row.date,
                "price_tip": row.price_tip or "",
                "currency": row.currency,
                "captured_at": row.captured_at,
                "screenshot_ref": row.screenshot_ref or "",
                "note": row.note or "",
            }
        )
    return output.getvalue()


def screenshot_ref_for_date(prefix: str | None, stay_date: date) -> str | None:
    if not prefix:
        return None
    return f"{prefix.rstrip('/')}/{stay_date.isoformat()}.png"


def normalize_currency(value: Any) -> str:
    text = str(value or "").strip().upper()
    if len(text) != 3 or not text.isalpha():
        raise ValueError("currency must be a 3-letter code")
    return text
