from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from io import StringIO
from typing import Any, Iterable


REQUIRED_COLUMNS = {"date"}


class AirbnbEvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class AirbnbPriceTipEvidence:
    date: str
    price_tip: Decimal | None = None
    currency: str | None = None
    captured_at: str | None = None
    screenshot_ref: str | None = None
    note: str | None = None


def _check_listing(row: dict[str, Any], listing_id: str | None) -> None:
    if listing_id is None:
        return
    for key in ("listing_id", "listingId"):
        if row.get(key) is not None and str(row[key]) != listing_id:
            raise AirbnbEvidenceError("Airbnb tip listing mismatch")


def parse_price_tip_csv(text: str, *, listing_id: str | None = None) -> list[AirbnbPriceTipEvidence]:
    reader = csv.DictReader(StringIO(text))
    if reader.fieldnames is None:
        raise AirbnbEvidenceError("CSV header is required")
    missing = REQUIRED_COLUMNS - set(reader.fieldnames)
    if missing:
        raise AirbnbEvidenceError(f"missing required Airbnb evidence column: {', '.join(sorted(missing))}")

    evidence = []
    for index, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        _check_listing(row, listing_id)
        evidence.append(parse_price_tip_row(row, line_number=index))
    return evidence


def parse_price_tip_json(text: str, *, listing_id: str | None = None) -> list[AirbnbPriceTipEvidence]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AirbnbEvidenceError(f"invalid JSON: {exc.msg}") from exc

    if isinstance(payload, dict):
        _check_listing(payload, listing_id)
    rows = payload.get("price_tips") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise AirbnbEvidenceError("JSON payload must be a list or contain price_tips")

    evidence = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise AirbnbEvidenceError(f"entry {index}: price-tip entry must be an object")
        _check_listing(row, listing_id)
        evidence.append(parse_price_tip_mapping(row, entry_number=index))
    return evidence


def parse_price_tip_mapping(row: dict[str, Any], *, entry_number: int) -> AirbnbPriceTipEvidence:
    date = require_text(row.get("date"), "date", line_number=entry_number)
    currency = optional_text(row.get("currency"))
    if currency is not None and len(currency) != 3:
        raise AirbnbEvidenceError(f"entry {entry_number}: currency must be a 3-letter code")

    return AirbnbPriceTipEvidence(
        date=date,
        price_tip=parse_optional_decimal(row.get("price_tip"), line_number=entry_number),
        currency=currency.upper() if currency else None,
        captured_at=optional_text(row.get("captured_at")),
        screenshot_ref=optional_text(row.get("screenshot_ref")),
        note=optional_text(row.get("note")),
    )


def parse_price_tip_row(row: dict[str, str | None], *, line_number: int) -> AirbnbPriceTipEvidence:
    date = require_text(row.get("date"), "date", line_number=line_number)
    currency = optional_text(row.get("currency"))
    if currency is not None and len(currency) != 3:
        raise AirbnbEvidenceError(f"line {line_number}: currency must be a 3-letter code")

    return AirbnbPriceTipEvidence(
        date=date,
        price_tip=parse_optional_decimal(row.get("price_tip"), line_number=line_number),
        currency=currency.upper() if currency else None,
        captured_at=optional_text(row.get("captured_at")),
        screenshot_ref=optional_text(row.get("screenshot_ref")),
        note=optional_text(row.get("note")),
    )


def build_airbnb_evidence_snapshot(
    evidence: Iterable[AirbnbPriceTipEvidence],
    *,
    listing_id: str | None = None,
) -> dict[str, object]:
    return {
        "schema_version": "ratelette.airbnb.evidence/v1",
        "source": "airbnb",
        "listing_id": listing_id,
        "price_tips": [serialize_evidence(item) for item in evidence],
    }


def serialize_evidence(evidence: AirbnbPriceTipEvidence) -> dict[str, object]:
    data = asdict(evidence)
    if evidence.price_tip is not None:
        data["price_tip"] = str(evidence.price_tip)
    return data


def parse_optional_decimal(value: Any, *, line_number: int) -> Decimal | None:
    text = optional_text(value)
    if text is None:
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise AirbnbEvidenceError(f"line {line_number}: price_tip must be numeric") from exc
    if not amount.is_finite() or amount <= 0:
        raise AirbnbEvidenceError(f"line {line_number}: price_tip must be finite and positive")
    return amount


def require_text(value: Any, name: str, *, line_number: int) -> str:
    text = optional_text(value)
    if text is None:
        raise AirbnbEvidenceError(f"line {line_number}: {name} is required")
    return text


def optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
