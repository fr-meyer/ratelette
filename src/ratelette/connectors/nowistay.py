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


def require_value(value: str, name: str) -> str:
    if not value:
        raise ValueError(f"{name} is required")
    return value
