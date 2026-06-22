from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from io import StringIO
from typing import Any, Iterable

from ratelette.ranges import (
    PriceRange,
    PriceRangeError,
    PriceRangeValidationError,
    price_range_from_mapping,
    validate_price_ranges,
)


PRICE_RANGE_SNAPSHOT_SCHEMA = "ratelette.price_ranges/v1"

FIELDNAMES = [
    "listing_id",
    "stay_date",
    "currency",
    "local_min",
    "target",
    "local_max",
    "source",
    "evidence_ref",
    "evidence_observed_at",
    "valid_from",
    "valid_to",
    "note",
]


@dataclass(frozen=True)
class ImportErrorDetail:
    line: int | None
    message: str


@dataclass(frozen=True)
class RangeImportResult:
    ranges: list[PriceRange]
    errors: list[ImportErrorDetail]

    @property
    def ok(self) -> bool:
        return not self.errors

    def raise_for_errors(self) -> None:
        if self.errors:
            messages = [
                f"line {error.line}: {error.message}" if error.line else error.message
                for error in self.errors
            ]
            raise PriceRangeValidationError(messages)


def import_price_ranges_csv(
    text: str,
    *,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
) -> RangeImportResult:
    reader = csv.DictReader(StringIO(text))
    if reader.fieldnames is None:
        return RangeImportResult([], [ImportErrorDetail(1, "CSV header is required")])

    ranges: list[PriceRange] = []
    errors: list[ImportErrorDetail] = []
    for line_number, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        try:
            ranges.append(price_range_from_mapping(row))
        except PriceRangeError as exc:
            errors.append(ImportErrorDetail(line_number, str(exc)))

    errors.extend(
        validation_errors(
            ranges,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
        )
    )
    return RangeImportResult(ranges, errors)


def import_price_ranges_json(
    text: str,
    *,
    reference_date: Any | None = None,
    max_evidence_age_days: int | None = None,
) -> RangeImportResult:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return RangeImportResult([], [ImportErrorDetail(None, f"invalid JSON: {exc.msg}")])

    if isinstance(payload, dict):
        rows = payload.get("ranges")
    else:
        rows = payload
    if not isinstance(rows, list):
        return RangeImportResult([], [ImportErrorDetail(None, "JSON payload must be a list or contain ranges")])

    ranges: list[PriceRange] = []
    errors: list[ImportErrorDetail] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            errors.append(ImportErrorDetail(index, "range entry must be an object"))
            continue
        try:
            ranges.append(price_range_from_mapping(row))
        except PriceRangeError as exc:
            errors.append(ImportErrorDetail(index, str(exc)))

    errors.extend(
        validation_errors(
            ranges,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
        )
    )
    return RangeImportResult(ranges, errors)


def export_price_ranges_csv(ranges: Iterable[PriceRange]) -> str:
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=FIELDNAMES, lineterminator="\n")
    writer.writeheader()
    for price_range in ranges:
        writer.writerow(price_range.as_dict())
    return output.getvalue()


def export_price_ranges_json(ranges: Iterable[PriceRange]) -> str:
    return json.dumps(build_price_range_snapshot(ranges), indent=2, sort_keys=True) + "\n"


def build_price_range_snapshot(ranges: Iterable[PriceRange]) -> dict[str, Any]:
    return {
        "schema_version": PRICE_RANGE_SNAPSHOT_SCHEMA,
        "ranges": [price_range.as_dict() for price_range in ranges],
    }


def validation_errors(
    ranges: list[PriceRange],
    *,
    reference_date: Any | None,
    max_evidence_age_days: int | None,
) -> list[ImportErrorDetail]:
    try:
        validate_price_ranges(
            ranges,
            reference_date=reference_date,
            max_evidence_age_days=max_evidence_age_days,
        )
    except PriceRangeValidationError as exc:
        return [ImportErrorDetail(None, error) for error in exc.errors]
    return []


def import_result_to_dict(result: RangeImportResult) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "ranges": [price_range.as_dict() for price_range in result.ranges],
        "errors": [asdict(error) for error in result.errors],
    }
