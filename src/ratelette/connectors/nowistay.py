from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


READ_ONLY_OPERATIONS = frozenset(
    {
        "property.get",
        "calendar.get",
        "rates.get",
        "reservations.list",
        "channel_settings.get",
    }
)

READ_ONLY_MCP_TOOLS = frozenset(
    {
        "nowistay__get_property",
        "nowistay__get_calendar_ari",
        "nowistay__list_bookings",
        "nowistay__list_properties",
    }
)

MCP_TOOL_BY_OPERATION = {
    "property.get": "nowistay__get_property",
    "calendar.get": "nowistay__get_calendar_ari",
    "rates.get": "nowistay__get_calendar_ari",
    "reservations.list": "nowistay__list_bookings",
}


class NowistayError(RuntimeError):
    pass


class UnsafeNowistayOperation(NowistayError):
    pass


class NowistayTransport(Protocol):
    def call(self, operation: str, params: dict[str, Any]) -> Any:
        """Call a mapped Nowistay MCP/API read operation."""


@dataclass(frozen=True)
class DateWindow:
    start: str
    end: str


class NowistayClient:
    def __init__(self, transport: NowistayTransport) -> None:
        self.transport = transport

    def property(self, property_id: str) -> Any:
        return self.call("property.get", {"property_id": require_value(property_id, "property_id")})

    def calendar(self, *, property_id: str, window: DateWindow) -> Any:
        return self.call(
            "calendar.get",
            {
                "property_id": require_value(property_id, "property_id"),
                "start": require_value(window.start, "start"),
                "end": require_value(window.end, "end"),
            },
        )

    def rates(self, *, property_id: str, window: DateWindow) -> Any:
        return self.call(
            "rates.get",
            {
                "property_id": require_value(property_id, "property_id"),
                "start": require_value(window.start, "start"),
                "end": require_value(window.end, "end"),
            },
        )

    def reservations(self, *, property_id: str, window: DateWindow) -> Any:
        return self.call(
            "reservations.list",
            {
                "property_id": require_value(property_id, "property_id"),
                "start": require_value(window.start, "start"),
                "end": require_value(window.end, "end"),
            },
        )

    def channel_settings(self, property_id: str) -> Any:
        return self.call(
            "channel_settings.get",
            {"property_id": require_value(property_id, "property_id")},
        )

    def snapshot(self, *, property_id: str, window: DateWindow) -> dict[str, Any]:
        return {
            "schema_version": "ratelette.nowistay.snapshot/v1",
            "source": "nowistay",
            "property_id": property_id,
            "window": {"start": window.start, "end": window.end},
            "property": self.property(property_id),
            "calendar": self.calendar(property_id=property_id, window=window),
            "rates": self.rates(property_id=property_id, window=window),
            "reservations": self.reservations(property_id=property_id, window=window),
            "channel_settings": self.channel_settings(property_id),
        }

    def call(self, operation: str, params: dict[str, Any]) -> Any:
        assert_read_only_operation(operation)
        return self.transport.call(operation, params)


def assert_read_only_operation(operation: str) -> None:
    if operation not in READ_ONLY_OPERATIONS:
        raise UnsafeNowistayOperation(f"Nowistay operation is not in the read-only allowlist: {operation}")


def assert_read_only_mcp_tool(tool_name: str) -> None:
    if tool_name not in READ_ONLY_MCP_TOOLS:
        raise UnsafeNowistayOperation(f"Nowistay MCP tool is not in the read-only allowlist: {tool_name}")


def mcp_tool_for_operation(operation: str) -> str:
    assert_read_only_operation(operation)
    try:
        return MCP_TOOL_BY_OPERATION[operation]
    except KeyError as exc:
        raise UnsafeNowistayOperation(f"Nowistay operation has no safe MCP mapping: {operation}") from exc


def require_value(value: str, name: str) -> str:
    if not value:
        raise ValueError(f"{name} is required")
    return value
