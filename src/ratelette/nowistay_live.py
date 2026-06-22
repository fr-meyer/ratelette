from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping

from ratelette.connectors.nowistay import DateWindow, NowistayClient, NowistayError, NowistayTransport
from ratelette.connectors.nowistay import mcp_tool_for_operation
from ratelette.nowistay_refresh import NowistayRefreshResult, normalize_nowistay_current_state
from ratelette.provider_contracts import (
    NOWISTAY_REFRESH_CONTRACT,
    PROVIDER_NOWISTAY,
    assert_provider_refresh_mcp_tool,
    assert_provider_refresh_operation,
)
from ratelette.ranges import parse_date, parse_datetime


NOWISTAY_LIVE_SNAPSHOT_SCHEMA = "ratelette.nowistay.live_snapshot/v1"
ToolCallable = Callable[[dict[str, Any]], Any]


class NowistayReadOnlyToolTransport(NowistayTransport):
    def __init__(self, tools: Mapping[str, ToolCallable]) -> None:
        self.tools = dict(tools)
        self.calls: list[dict[str, Any]] = []

    def call(self, operation: str, params: dict[str, Any]) -> Any:
        assert_provider_refresh_operation(PROVIDER_NOWISTAY, operation)
        tool_name = mcp_tool_for_operation(operation)
        assert_provider_refresh_mcp_tool(PROVIDER_NOWISTAY, tool_name)
        try:
            tool = self.tools[tool_name]
        except KeyError as exc:
            raise NowistayError(f"Nowistay read-only tool is not configured: {tool_name}") from exc
        self.calls.append({"operation": operation, "tool": tool_name, "params": dict(params)})
        return tool(dict(params))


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
            "provider_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(),
            "asserted_operations": self.asserted_operations,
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
    observed_at: str | datetime,
    default_currency: str = "EUR",
    evidence_ref: str = "nowistay-live-snapshot",
    include_reservations: bool = True,
) -> NowistayLiveRefreshResult:
    if not listing_id.strip():
        raise ValueError("listing_id is required")
    if not property_id.strip():
        raise ValueError("property_id is required")
    window = DateWindow(
        start=parse_date(start, "start").isoformat(),
        end=parse_date(end, "end").isoformat(),
    )
    observed = parse_datetime(observed_at, "observed_at")

    operations = ["property.get", "calendar.get", "rates.get"]
    if include_reservations:
        operations.append("reservations.list")
    for operation in operations:
        assert_provider_refresh_operation(PROVIDER_NOWISTAY, operation)

    property_payload = client.property(property_id)
    calendar_payload = client.calendar(property_id=property_id, window=window)
    rates_payload = client.rates(property_id=property_id, window=window)
    reservations_payload = client.reservations(property_id=property_id, window=window) if include_reservations else []
    snapshot = {
        "schema_version": NOWISTAY_LIVE_SNAPSHOT_SCHEMA,
        "source": "nowistay",
        "mode": "read-only",
        "writes_enabled": False,
        "property_id": property_id,
        "window": {"start": window.start, "end": window.end},
        "property": property_payload,
        "calendar": calendar_payload,
        "rates": rates_payload,
        "reservations": reservations_payload,
    }
    current_state = normalize_nowistay_current_state(
        calendar_payload,
        listing_id=listing_id,
        property_id=property_id,
        observed_at=observed,
        default_currency=default_currency,
        source="nowistay-live-readonly",
        evidence_ref=evidence_ref,
    )
    return NowistayLiveRefreshResult(
        listing_id=listing_id,
        property_id=property_id,
        window=window,
        observed_at=observed,
        source="nowistay-live-readonly",
        evidence_ref=evidence_ref,
        snapshot=snapshot,
        current_state=current_state,
        asserted_operations=operations,
    )
