from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from io import StringIO
from typing import Iterable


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


def parse_price_tip_csv(text: str) -> list[AirbnbPriceTipEvidence]:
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
        evidence.append(parse_price_tip_row(row, line_number=index))
    return evidence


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


def parse_optional_decimal(value: str | None, *, line_number: int) -> Decimal | None:
    text = optional_text(value)
    if text is None:
        return None
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise AirbnbEvidenceError(f"line {line_number}: price_tip must be numeric") from exc


def require_text(value: str | None, name: str, *, line_number: int) -> str:
    text = optional_text(value)
    if text is None:
        raise AirbnbEvidenceError(f"line {line_number}: {name} is required")
    return text


def optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None
