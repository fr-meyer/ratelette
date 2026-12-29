from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterable

from ratelette.comparison import CurrentPrice
from ratelette.connectors.pricelabs import PriceLabsClient
from ratelette.provider_contracts import (
    PROVIDER_PRICELABS,
    PRICELABS_REFRESH_CONTRACT,
    assert_provider_refresh_operation,
)
from ratelette.ranges import parse_date, parse_datetime, parse_money


PRICELABS_CURRENT_STATE_SCHEMA = "ratelette.pricelabs.current_state/v1"

DATE_KEYS = ("stay_date", "date", "day")
PRICE_KEYS = (
    "price",
    "rate",
    "amount",
    "final_price",
    "recommended_price",
    "base_price",
    "listing_price",
)
CURRENCY_KEYS = ("currency", "currency_code")
ROW_CONTAINER_KEYS = (
    "listing_prices",
    "prices",
    "calendar",
    "calendar_data",
    "data",
    "items",
    "days",
    "dates",
    "date_prices",
)


@dataclass(frozen=True)
class PriceLabsStateItem:
    listing_id: str
    pms: str
    stay_date: str
    currency: str
    price: str
    source: str
    evidence_ref: str
    observed_at: str
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PriceLabsNormalizationErrorDetail:
    index: int
    message: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PriceLabsRefreshResult:
    listing_id: str
    pms: str
    property_id: str | None
    observed_at: datetime
    source: str
    evidence_ref: str
    snapshot: dict[str, Any]
    items: list[PriceLabsStateItem]
    current_prices: list[CurrentPrice]
    errors: list[PriceLabsNormalizationErrorDetail]
    asserted_operations: list[str]

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self, *, include_snapshot: bool = True) -> dict[str, Any]:
        dates = sorted(item.stay_date for item in self.items)
        payload = {
            "schema_version": PRICELABS_CURRENT_STATE_SCHEMA,
            "listing_id": self.listing_id,
            "pms": self.pms,
            "property_id": self.property_id,
            "observed_at": self.observed_at.isoformat(),
            "source": self.source,
            "evidence_ref": self.evidence_ref,
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": PRICELABS_REFRESH_CONTRACT.as_dict(),
            "asserted_operations": self.asserted_operations,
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
        if include_snapshot:
            payload["snapshot"] = self.snapshot
        return payload


def fetch_pricelabs_live_refresh(
    client: PriceLabsClient,
    *,
    pms: str,
    listing_id: str,
    observed_at: str | datetime,
    property_id: str | None = None,
    default_currency: str = "EUR",
    evidence_ref: str = "pricelabs-live-snapshot",
    reason: bool = False,
    include_neighborhood: bool = False,
) -> PriceLabsRefreshResult:
    operations = ["listing.get", "overrides.get", "listing_prices.get"]
    if include_neighborhood:
        operations.append("neighborhood_data.get")
    for operation in operations:
        assert_provider_refresh_operation(PROVIDER_PRICELABS, operation)

    snapshot = client.snapshot(
        pms=pms,
        listing_id=listing_id,
        reason=reason,
        include_neighborhood=include_neighborhood,
    )
    return normalize_pricelabs_snapshot(
        snapshot,
        pms=pms,
        listing_id=listing_id,
        property_id=property_id,
        observed_at=observed_at,
        default_currency=default_currency,
        evidence_ref=evidence_ref,
        asserted_operations=operations,
    )


def normalize_pricelabs_snapshot(
    snapshot: dict[str, Any],
    *,
    pms: str,
    listing_id: str,
    observed_at: str | datetime,
    property_id: str | None = None,
    default_currency: str = "EUR",
    source: str = "pricelabs-readonly",
    evidence_ref: str = "pricelabs-live-snapshot",
    asserted_operations: list[str] | None = None,
) -> PriceLabsRefreshResult:
    if not listing_id.strip():
        raise ValueError("listing_id is required")
    if not pms.strip():
        raise ValueError("pms is required")
    observed = parse_datetime(observed_at, "observed_at")
    currency = normalize_currency(default_currency)
    _validate_price_context(snapshot.get("listing_prices"), listing_id, property_id, pms, currency)
    rows = list(iter_price_rows(snapshot.get("listing_prices")))
    items: list[PriceLabsStateItem] = []
    current_prices: list[CurrentPrice] = []
    errors: list[PriceLabsNormalizationErrorDetail] = []
    if not rows:
        errors.append(
            PriceLabsNormalizationErrorDetail(
                index=0,
                message="no PriceLabs listing price rows found",
            )
        )

    for index, row in enumerate(rows, start=1):
        try:
            item = state_item_from_mapping(
                row,
                listing_id=listing_id,
                pms=pms,
                observed_at=observed,
                default_currency=currency,
                source=source,
                evidence_ref=evidence_ref,
            )
        except ValueError as exc:
            errors.append(PriceLabsNormalizationErrorDetail(index=index, message=str(exc)))
            continue
        items.append(item)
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

    return PriceLabsRefreshResult(
        listing_id=listing_id,
        pms=pms,
        property_id=property_id,
        observed_at=observed,
        source=source,
        evidence_ref=evidence_ref,
        snapshot=snapshot,
        items=items,
        current_prices=current_prices,
        errors=errors,
        asserted_operations=asserted_operations or [],
    )


def price_evidence_nodes(payload: Any) -> Iterable[dict[str, Any]]:
    """Include parent groups and fallback wrappers accepted by iter_price_rows."""
    if isinstance(payload, dict):
        yield payload
        for value in payload.values():
            yield from price_evidence_nodes(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from price_evidence_nodes(item)


def _validate_price_context(payload, listing_id, property_id, pms, default_currency):
    # Normalized rows inherit the request identity and can be exported without
    # the source snapshot. Refuse conflicting labels before that information is lost.
    expected = {"id": listing_id, "listing_id": listing_id, "listingId": listing_id,
                "property_id": property_id, "propertyId": property_id, "pms": pms}
    codes = set()
    for node in price_evidence_nodes(payload):
        for field, target in expected.items():
            if field not in node or target is None:
                continue
            value = node[field]
            if type(value) is int and field != "pms":
                value = str(value)
            if value != target:
                raise ValueError(f"PriceLabs snapshot scope mismatch: {field}")
        for key in CURRENCY_KEYS:
            if node.get(key) not in (None, ""):
                codes.add(normalize_currency(node[key]))
        if has_price_row_shape(node):
            if not first_present(node, CURRENCY_KEYS):
                codes.add(default_currency)
            dates = [node[key] for key in DATE_KEYS if node.get(key) not in (None, "")]
            if len(dates) > 1 and len({parse_date(day, "date") for day in dates}) != 1:
                raise ValueError("conflicting PriceLabs stay dates")
    if len(codes) > 1:
        raise ValueError("conflicting review currencies")


def iter_price_rows(payload: Any) -> Iterable[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                if has_price_row_shape(item):
                    yield item
                else:
                    yield from iter_price_rows(item)
        return
    if not isinstance(payload, dict):
        return
    if has_price_row_shape(payload):
        yield payload
        return
    yielded = False
    for key in ROW_CONTAINER_KEYS:
        value = payload.get(key)
        if isinstance(value, (dict, list)):
            for row in iter_price_rows(value):
                yielded = True
                yield row
    if yielded:
        return
    for value in payload.values():
        if isinstance(value, (dict, list)):
            yield from iter_price_rows(value)


def has_price_row_shape(row: dict[str, Any]) -> bool:
    return first_present(row, DATE_KEYS) is not None and first_present(row, PRICE_KEYS) is not None


def state_item_from_mapping(
    row: dict[str, Any],
    *,
    listing_id: str,
    pms: str,
    observed_at: datetime,
    default_currency: str,
    source: str,
    evidence_ref: str,
) -> PriceLabsStateItem:
    stay_date = parse_date(first_present(row, DATE_KEYS), "date").isoformat()
    price_value = parse_required_money(first_present(row, PRICE_KEYS))
    currency = normalize_currency(first_present(row, CURRENCY_KEYS) or default_currency)
    return PriceLabsStateItem(
        listing_id=listing_id,
        pms=pms,
        stay_date=stay_date,
        currency=currency,
        price=str(price_value),
        source=source,
        evidence_ref=evidence_ref,
        observed_at=observed_at.isoformat(),
        reason=optional_text(row.get("reason")),
    )


def first_present(row: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def parse_required_money(value: Any) -> Decimal:
    if value in (None, "", -1, "-1"):
        raise ValueError("price is required")
    return parse_money(value, "price")


def optional_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)


def normalize_currency(value: Any) -> str:
    text = str(value or "").strip().upper()
    if len(text) != 3 or not text.isalpha():
        raise ValueError("currency must be a 3-letter code")
    return text
