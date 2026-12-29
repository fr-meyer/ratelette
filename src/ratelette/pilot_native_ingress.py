"""Trusted native-channel bridge; no CLI, listener, tool or HTTP registration.

The operator owns this closure and its fixed runner inputs. Only the reviewed
native WhatsApp callsite may deliver the DTO; validation is not authentication
of arbitrary JSON supplied by a model or a public endpoint.
"""
from __future__ import annotations

from datetime import datetime, timezone
import inspect
from typing import Callable

from ratelette.pilot_live_approval import PilotInboundWhatsAppMessage, PilotWhatsAppRoute
from ratelette.pilot_runner import run_guarded_pilot

# Source-only release. There is no message, environment or operator switch.
NATIVE_PILOT_RUNTIME_ENABLED = False
SCHEMA = "ratelette.native_whatsapp_approval/v1"
_FIELDS = {"schema_version", "message_id", "account_id", "agent_id", "sender_e164",
           "receiver_e164", "chat_sender_e164", "chat_kind", "from_me", "forwarded",
           "sent_at_ms", "received_at_ms", "text", "singleton", "plain_text"}


class PilotNativeIngressError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def normalize_native_pilot_message(payload: dict, route: PilotWhatsAppRoute) -> PilotInboundWhatsAppMessage:
    """Snapshot a narrow producer contract; reject every uncertain authority fact."""
    try:
        route.as_dict()
        if (type(payload) is not dict or set(payload) != _FIELDS
            or payload["schema_version"] != SCHEMA
            or payload["chat_kind"] != "direct"
            or payload["from_me"] is not False or payload["forwarded"] is not False
            or payload["singleton"] is not True or payload["plain_text"] is not True
            or any(payload[k] != getattr(route, k) for k in route.__dict__)
            or payload["chat_sender_e164"] != route.sender_e164
            or type(payload["message_id"]) is not str or not payload["message_id"]
            or type(payload["text"]) is not str
            or any(type(payload[k]) is not int or not 0 < payload[k] < 2**53
                   for k in ("sent_at_ms", "received_at_ms"))
            or payload["sent_at_ms"] > payload["received_at_ms"]):
            raise ValueError()
        return PilotInboundWhatsAppMessage(
            message_id=payload["message_id"], account_id=payload["account_id"],
            agent_id=payload["agent_id"], sender_e164=payload["sender_e164"],
            receiver_e164=payload["receiver_e164"], chat_sender_e164=payload["chat_sender_e164"],
            chat_kind=payload["chat_kind"], from_me=False, forwarded=False,
            sent_at=datetime.fromtimestamp(payload["sent_at_ms"] / 1000, timezone.utc),
            received_at=datetime.fromtimestamp(payload["received_at_ms"] / 1000, timezone.utc),
            text=payload["text"],
        )
    except Exception:
        raise PilotNativeIngressError("native-approval-metadata-blocked") from None


def bind_native_pilot_handler(*, route: PilotWhatsAppRoute, runtime_enabled: bool = False,
                              current_native_authority: Callable[[], bool] | None = None,
                              **runner_inputs) -> Callable[[dict], object]:
    """Bind fixed operator configuration once, before processing any message.

    No message fields select a packet, root, credential, transport or enablement.
    Python's trusted process is the boundary, not hostile in-process code.
    """
    route.as_dict()
    if type(runtime_enabled) is not bool or {"route", "message", "runtime_enabled"} & runner_inputs.keys():
        raise PilotNativeIngressError("native-approval-configuration-blocked")
    if runtime_enabled and not NATIVE_PILOT_RUNTIME_ENABLED:
        raise PilotNativeIngressError("native-pilot-runtime-disabled")
    if runtime_enabled and (not callable(current_native_authority)
                            or inspect.iscoroutinefunction(current_native_authority)):
        raise PilotNativeIngressError("native-current-authority-required")
    inputs = dict(runner_inputs)

    def handle(payload: dict):
        message = normalize_native_pilot_message(payload, route)
        return run_guarded_pilot(
            route=route, message=message, runtime_enabled=runtime_enabled,
            current_native_authority=current_native_authority, **inputs)

    return handle
