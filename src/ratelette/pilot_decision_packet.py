"""Freeze one exact supervised pilot proposal for separate owner review.

No approval is created here. There is no provider call, live gate, journal,
dispatch, scheduler, or write authority.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_exact_batch import build_pilot_exact_minmax_batch
from ratelette.pilot_journal import _canonical, _digest
from ratelette.pilot_package import PilotApprovalPackage

SCHEMA = "ratelette.pilot_decision_packet/v1"
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}\Z", re.ASCII)
_MAX_WINDOW = timedelta(minutes=10)
_E164 = re.compile(r"\+[1-9][0-9]{7,14}\Z", re.ASCII)


class PilotDecisionPacketError(ValueError):
    """Safe category only; never disclose a private plan or request."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotDecisionPacket:
    _data: bytes
    packet_hash: str
    plan_hash: str
    entry_hash: str
    request_hash: str
    execution_id: str
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return a copy of the private review packet, never authority."""
        return json.loads(self._data)


def prepare_pilot_decision_packet(
    *, package: PilotApprovalPackage, reason: str, execution_id: str,
    window_start: datetime, window_end: datetime,
    owner_sender_e164: str, bot_receiver_e164: str,
    bot_account_id: str, agent_id: str,
    now: datetime | None = None,
) -> PilotDecisionPacket:
    """Bind a frozen plan, exact wire request and short operating window.

    The caller must authenticate the plan/entry hashes and configured
    WhatsApp route through a separate owner channel. The returned digest is
    a reference for a later, separate
    live-pilot decision; possessing the packet does not authorize execution.
    """
    try:
        current = now if now is not None else datetime.now(timezone.utc)
        if (type(package) is not PilotApprovalPackage
            or type(execution_id) is not str
            or not _SAFE_ID.fullmatch(execution_id)
            or any(type(value) is not str or not _E164.fullmatch(value)
                   for value in (owner_sender_e164, bot_receiver_e164))
            or owner_sender_e164 == bot_receiver_e164
            or any(type(value) is not str or not _SAFE_ID.fullmatch(value)
                   for value in (bot_account_id, agent_id))
            or any(type(value) is not datetime or value.tzinfo is None
                   or value.utcoffset() is None
                   for value in (current, window_start, window_end))):
            raise ValueError()
        start = window_start.astimezone(timezone.utc)
        end = window_end.astimezone(timezone.utc)
        current = current.astimezone(timezone.utc)
        if not (current <= start < end
                and end - start <= _MAX_WINDOW
                and start - current <= timedelta(days=1)):
            raise ValueError()

        batch = build_pilot_exact_minmax_batch(package=package, reason=reason)
        plan, entry = package.plan(), package.approval_entry()
        request = {"method": "POST", "path": batch.path(), "body": batch.as_body()}
        request_hash = _digest(request)
        item = batch.overrides[0]
        scope = plan["pilot_scope"]
        verification = plan["pilot_verification_scope"]
        if (plan_hash(plan) != package.plan_hash
            or plan_hash(entry.as_dict()) != package.entry_hash
            or entry.decided_at > current
            or scope["request_hash"] != request_hash
            or verification["price_basis"] != "nightly"):
            raise ValueError()
        data = {
            "schema_version": SCHEMA,
            "mode": "review-only",
            "decision": "pending-separate-live-approval",
            "plan_id": plan["id"],
            "plan_hash": package.plan_hash,
            "approval_entry_hash": package.entry_hash,
            "plan_approver": entry.approver,
            "execution_id": execution_id,
            "owner_approval_route": {
                "channel": "whatsapp",
                "chat_kind": "direct",
                "account_id": bot_account_id,
                "agent_id": agent_id,
                "sender_e164": owner_sender_e164,
                "receiver_e164": bot_receiver_e164,
            },
            "scope": {
                "listing_id": batch.listing_id,
                "pms": batch.pms,
                "property_id": verification["property_id"],
                "currency": item.currency,
                "stay_date": item.date,
                "price_basis": "nightly",
            },
            "request": request,
            "request_hash": request_hash,
            "after_snapshot_path": scope["after_snapshot_path"],
            "window_start": start.isoformat(),
            "window_end": end.isoformat(),
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "source_authentication_proven": False,
            "automatic_retry_allowed": False,
            "rollback_authorized": False,
            "live_pilot_complete": False,
            "automation_ready": False,
        }
        frozen = _canonical(data)
        if len(frozen) > 1_048_576:
            raise ValueError()
        return PilotDecisionPacket(
            frozen, _digest(data), package.plan_hash, package.entry_hash,
            request_hash, execution_id,
        )
    except Exception:
        raise PilotDecisionPacketError("pilot-decision-packet-blocked") from None
