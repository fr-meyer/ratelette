from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ratelette.connectors.nowistay import (
    CALENDAR_PATH_TEMPLATE,
    TOKEN_PATH,
    DateWindow,
    NowistayClient,
)
from ratelette.nowistay_refresh import NowistayRefreshResult, normalize_nowistay_current_state
from ratelette.provider_contracts import (
    NOWISTAY_REFRESH_CONTRACT,
    PROVIDER_NOWISTAY,
    assert_provider_refresh_operation,
)
from ratelette.ranges import parse_date, parse_datetime


NOWISTAY_LIVE_SNAPSHOT_SCHEMA = "ratelette.nowistay.live_snapshot/v2"
_RECEIPT_KEYS = {
    "method", "route", "query", "status", "started_at", "completed_at",
    "response_sha256",
}


def scoped_calendar_receipts(
    receipts: list[dict[str, Any]], *, property_id: str, window: DateWindow,
) -> list[dict[str, Any]]:
    """Return exactly the business receipt from one calendar invocation.

    A cache miss may also emit one OAuth receipt. That credential-exchange
    receipt is valid transport metadata, but it is not evidence for the
    requested property/date observation and must not leak into its snapshot.
    """
    route = CALENDAR_PATH_TEMPLATE.format(property_id=property_id)
    query = {"from": window.start, "to": window.end}
    calendar: list[dict[str, Any]] = []
    token_count = 0
    for receipt in receipts:
        if not isinstance(receipt, dict) or set(receipt) != _RECEIPT_KEYS:
            raise ValueError("Nowistay receipt is invalid")
        if (
            receipt.get("method") == "GET"
            and receipt.get("route") == route
            and receipt.get("query") == query
        ):
            calendar.append(dict(receipt))
        elif (
            receipt.get("method") == "POST"
            and receipt.get("route") == TOKEN_PATH
            and receipt.get("query") == {}
        ):
            token_count += 1
        else:
            raise ValueError("Nowistay receipt is outside the requested calendar scope")
    if (
        len(calendar) != 1
        or token_count > 1
        or receipts[-1] != calendar[0]
        or (token_count == 1 and receipts[0].get("route") != TOKEN_PATH)
    ):
        raise ValueError("Nowistay calendar receipt is required")
    return calendar


@dataclass(frozen=True)
class NowistayLiveRefreshResult:
    listing_id: str
    property_id: str
    window: DateWindow
    observed_at: datetime
    source: str
    evidence_ref: str
    snapshot: dict[str, Any]
    current_state: NowistayRefreshResult
    asserted_operations: list[str]
    receipts: list[dict[str, Any]]

    @property
    def ok(self) -> bool:
        return self.current_state.ok

    def as_dict(self, *, include_snapshot: bool = True) -> dict[str, Any]:
        payload = {
            "schema_version": NOWISTAY_LIVE_SNAPSHOT_SCHEMA,
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "window": {"start": self.window.start, "end": self.window.end},
            "observed_at": self.observed_at.isoformat(),
            "source": self.source,
            "evidence_ref": self.evidence_ref,
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(),
            "asserted_operations": self.asserted_operations,
            "receipts": self.receipts,
            "current_state": self.current_state.as_dict(),
        }
        if include_snapshot:
            payload["snapshot"] = self.snapshot
        return payload


def fetch_nowistay_live_refresh(
    client: NowistayClient,
    *,
    property_id: str,
    listing_id: str,
    start: str,
    end: str,
    default_currency: str = "EUR",
    evidence_ref: str = "nowistay-public-rest:calendar",
) -> NowistayLiveRefreshResult:
    if not listing_id.strip():
        raise ValueError("listing_id is required")
    if not property_id.strip():
        raise ValueError("property_id is required")
    start_date = parse_date(start, "start")
    end_date = parse_date(end, "end")
    if end_date < start_date:
        raise ValueError("end must not precede start")
    window = DateWindow(start=start_date.isoformat(), end=end_date.isoformat())
    operation = "calendar.get"
    assert_provider_refresh_operation(PROVIDER_NOWISTAY, operation)
    receipt_offset = len(client.calendar_receipts())
    calendar_payload = client.calendar(property_id=property_id, window=window)
    receipts = scoped_calendar_receipts(
        client.calendar_receipts()[receipt_offset:],
        property_id=property_id,
        window=window,
    )
    observed = parse_datetime(receipts[0].get("completed_at"), "observed_at")
    snapshot = {
        "schema_version": NOWISTAY_LIVE_SNAPSHOT_SCHEMA,
        "source": "nowistay-public-rest",
        "mode": "read-only",
        "writes_enabled": False,
        "provider_writes_enabled": False,
        "property_id": property_id,
        "window": {"start": window.start, "end": window.end},
        "calendar": calendar_payload,
        "receipts": receipts,
    }
    current_state = normalize_nowistay_current_state(
        calendar_payload,
        listing_id=listing_id,
        property_id=property_id,
        observed_at=observed,
        default_currency=default_currency,
        source="nowistay-public-rest",
        evidence_ref=evidence_ref,
    )
    return NowistayLiveRefreshResult(
        listing_id=listing_id,
        property_id=property_id,
        window=window,
        observed_at=observed,
        source="nowistay-public-rest",
        evidence_ref=evidence_ref,
        snapshot=snapshot,
        current_state=current_state,
        asserted_operations=[operation],
        receipts=receipts,
    )
