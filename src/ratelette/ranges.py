from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


class PriceRangeError(ValueError):
    pass


class PriceRangeValidationError(PriceRangeError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


@dataclass(frozen=True)
class PriceRange:
    listing_id: str
    stay_date: date
    currency: str
    local_min: Decimal
    target: Decimal
    local_max: Decimal
    source: str
    evidence_ref: str
    evidence_observed_at: datetime
    valid_from: date | None = None
    valid_to: date | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "stay_date", parse_date(self.stay_date, "stay_date"))
        object.__setattr__(self, "currency", str(self.currency).strip().upper())
        object.__setattr__(self, "local_min", parse_money(self.local_min, "local_min"))
        object.__setattr__(self, "target", parse_money(self.target, "target"))
        object.__setattr__(self, "local_max", parse_money(self.local_max, "local_max"))
        object.__setattr__(
            self,
            "evidence_observed_at",
            parse_datetime(self.evidence_observed_at, "evidence_observed_at"),
        )
        valid_from = parse_date(self.valid_from, "valid_from") if self.valid_from else self.stay_date
        valid_to = parse_date(self.valid_to, "valid_to") if self.valid_to else valid_from
        object.__setattr__(self, "valid_from", valid_from)
        object.__setattr__(self, "valid_to", valid_to)

    @property
    def identity_key(self) -> tuple[str, date, str]:
        return (self.listing_id, self.stay_date, self.source)

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("stay_date", "valid_from", "valid_to"):
            data[key] = data[key].isoformat() if data[key] else None
        data["evidence_observed_at"] = self.evidence_observed_at.isoformat()
        for key in ("local_min", "target", "local_max"):
            data[key] = str(data[key])
        return data


def price_range_from_mapping(data: dict[str, Any]) -> PriceRange:
    return PriceRange(
        listing_id=data.get("listing_id") or "",
        stay_date=data.get("stay_date") or data.get("date") or "",
        currency=data.get("currency") or "",
        local_min=data.get("local_min"),
        target=data.get("target"),
        local_max=data.get("local_max"),
        source=data.get("source") or "",
        evidence_ref=data.get("evidence_ref") or "",
        evidence_observed_at=data.get("evidence_observed_at") or data.get("observed_at") or "",
        valid_from=data.get("valid_from"),
        valid_to=data.get("valid_to"),
        note=data.get("note"),
    )


def validate_price_ranges(
    ranges: Iterable[PriceRange | dict[str, Any]],
    *,
    reference_date: date | datetime | str | None = None,
    max_evidence_age_days: int | None = None,
) -> list[PriceRange]:
    normalized = [
        item if isinstance(item, PriceRange) else price_range_from_mapping(item)
        for item in ranges
    ]
    errors: list[str] = []
    for index, price_range in enumerate(normalized, start=1):
        errors.extend(validate_price_range(price_range, index=index))

    if max_evidence_age_days is not None:
        if max_evidence_age_days < 0:
            errors.append("max_evidence_age_days must be non-negative")
        else:
            ref_date = parse_reference_date(reference_date)
            errors.extend(
                validate_evidence_freshness(
                    normalized,
                    reference_date=ref_date,
                    max_age_days=max_evidence_age_days,
                )
            )

    errors.extend(validate_no_overlaps(normalized))
    if errors:
        raise PriceRangeValidationError(errors)
    return normalized


def validate_price_range(price_range: PriceRange, *, index: int) -> list[str]:
    errors: list[str] = []
    prefix = f"range {index}"
    if not price_range.listing_id.strip():
        errors.append(f"{prefix}: listing_id is required")
    if len(price_range.currency) != 3 or not price_range.currency.isalpha():
        errors.append(f"{prefix}: currency must be a 3-letter code")
    if not price_range.source.strip():
        errors.append(f"{prefix}: source is required")
    if not price_range.evidence_ref.strip():
        errors.append(f"{prefix}: evidence_ref is required")
    for name in ("local_min", "target", "local_max"):
        if getattr(price_range, name) <= 0:
            errors.append(f"{prefix}: {name} must be positive")
    if price_range.local_min > price_range.target:
        errors.append(f"{prefix}: local_min must be less than or equal to target")
    if price_range.target > price_range.local_max:
        errors.append(f"{prefix}: target must be less than or equal to local_max")
    if price_range.valid_from and price_range.valid_to and price_range.valid_from > price_range.valid_to:
        errors.append(f"{prefix}: valid_from must be before or equal to valid_to")
    return errors


def validate_evidence_freshness(
    ranges: Iterable[PriceRange],
    *,
    reference_date: date,
    max_age_days: int,
) -> list[str]:
    threshold = reference_date - timedelta(days=max_age_days)
    errors = []
    for index, price_range in enumerate(ranges, start=1):
        observed_date = price_range.evidence_observed_at.date()
        if observed_date < threshold:
            errors.append(
                f"range {index}: evidence_observed_at is stale "
                f"({observed_date.isoformat()} before {threshold.isoformat()})"
            )
    return errors


def validate_no_overlaps(ranges: Iterable[PriceRange]) -> list[str]:
    by_key: dict[tuple[str, date, str], list[PriceRange]] = {}
    for price_range in ranges:
        by_key.setdefault(price_range.identity_key, []).append(price_range)

    errors = []
    for key, group in by_key.items():
        ordered = sorted(group, key=lambda item: (item.valid_from or item.stay_date, item.valid_to or item.stay_date))
        previous: PriceRange | None = None
        for current in ordered:
            if previous and previous.valid_to and current.valid_from and current.valid_from <= previous.valid_to:
                listing_id, stay_date, source = key
                errors.append(
                    "overlapping ranges for "
                    f"{listing_id} {stay_date.isoformat()} source={source}"
                )
                break
            previous = current
    return errors


def parse_money(value: Any, name: str) -> Decimal:
    if value is None or value == "":
        raise PriceRangeError(f"{name} is required")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise PriceRangeError(f"{name} must be numeric") from exc


def parse_date(value: date | datetime | str, name: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise PriceRangeError(f"{name} is required")
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise PriceRangeError(f"{name} must be an ISO date") from exc


def parse_datetime(value: datetime | str, name: str) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        raise PriceRangeError(f"{name} is required")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise PriceRangeError(f"{name} must be an ISO datetime") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_reference_date(value: date | datetime | str | None) -> date:
    if value is None:
        return datetime.now(timezone.utc).date()
    return parse_date(value, "reference_date")
