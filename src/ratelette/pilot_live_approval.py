"""Packet-bound owner decisions from a trusted direct WhatsApp ingress.

The route comes from independently verified host configuration; message
metadata comes from the authenticated channel callback, never an LLM/tool
argument or message text. This module does not connect or send to WhatsApp.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ratelette.pilot_decision_packet import (
    PilotDecisionPacket, SCHEMA as PACKET_SCHEMA, _E164, _SAFE_ID,
)
from ratelette.pilot_exact_batch import build_pilot_exact_minmax_batch
from ratelette.pilot_collection import CollectedPilotEvidence
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal, _canonical, _digest, _HASH
from ratelette.pilot_package import PilotApprovalPackage, _loads, _private_file
from ratelette.ranges import parse_date

SCHEMA = "ratelette.pilot_live_approval/v1"
_MESSAGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}\Z", re.ASCII)
_FALSE_FLAGS = ("writes_enabled", "provider_writes_enabled",
                "source_authentication_proven", "automatic_retry_allowed",
                "rollback_authorized", "live_pilot_complete", "automation_ready")


class PilotLiveApprovalError(ValueError):
    """Safe category only: no message, route, provider data or private path."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _time(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError()
    return result.astimezone(timezone.utc)


@dataclass(frozen=True)
class PilotWhatsAppRoute:
    account_id: str
    agent_id: str
    sender_e164: str
    receiver_e164: str

    def as_dict(self) -> dict:
        if (any(type(v) is not str or not _SAFE_ID.fullmatch(v)
                for v in (self.account_id, self.agent_id))
            or any(type(v) is not str or not _E164.fullmatch(v)
                   for v in (self.sender_e164, self.receiver_e164))
            or self.sender_e164 == self.receiver_e164):
            raise PilotLiveApprovalError("approval-route-blocked")
        return {"channel": "whatsapp", "chat_kind": "direct", **self.__dict__}


@dataclass(frozen=True)
class PilotInboundWhatsAppMessage:
    """Normalized trusted transport metadata, not claims parsed from text.

    The GCP callback must reject missing/unknown forwarding and chat metadata
    before constructing this object. No generic chat/agent tool may call it.
    received_at must be the ingress host timestamp, not a caller clock.
    """

    message_id: str
    account_id: str
    agent_id: str
    sender_e164: str
    receiver_e164: str
    chat_sender_e164: str
    chat_kind: str
    from_me: bool
    forwarded: bool
    sent_at: datetime
    received_at: datetime
    text: str


def pilot_live_approval_command(packet: PilotDecisionPacket) -> str:
    """The exact owner reply binds hash, date and one execution ID."""
    return (f"APPROVE PILOT {packet.packet_hash} "
            f"{packet.as_dict()['scope']['stay_date']} {packet.execution_id}")


def _bound_packet(
    *, packet: PilotDecisionPacket, package: PilotApprovalPackage,
    reason: str, route: PilotWhatsAppRoute,
) -> dict:
    """Rebuild all packet fields; this alone grants no window admission."""
    try:
        if (type(packet) is not PilotDecisionPacket
            or type(package) is not PilotApprovalPackage
            or type(route) is not PilotWhatsAppRoute
            or any(getattr(packet, flag) is not False for flag in _FALSE_FLAGS)
            or type(packet.execution_id) is not str
            or not _SAFE_ID.fullmatch(packet.execution_id)):
            raise ValueError()
        data = _loads(packet._data)
        batch = build_pilot_exact_minmax_batch(package=package, reason=reason)
        plan, entry = package.plan(), package.approval_entry()
        request = {"method": "POST", "path": batch.path(), "body": batch.as_body()}
        item = batch.overrides[0]
        start, end = _time(data["window_start"]), _time(data["window_end"])
        current = _utc_now()
        # Only the trusted host may delimit the rehearsal. An inbound message
        # or packet cannot open a closed date. An unset policy admits no stay.
        if (not timedelta(0) < end - start <= timedelta(minutes=10)
            or entry.decided_at > current or item.date < current.date().isoformat()
            or os.environ.get("RATELETTE_PILOT_ALLOWED_STAY_DATE") != item.date):
            raise ValueError()
        expected = {
            "schema_version": PACKET_SCHEMA, "mode": "review-only",
            "decision": "pending-separate-live-approval", "plan_id": plan["id"],
            "plan_hash": package.plan_hash, "approval_entry_hash": package.entry_hash,
            "plan_approver": entry.approver, "execution_id": packet.execution_id,
            "owner_approval_route": route.as_dict(),
            "scope": {"listing_id": batch.listing_id, "pms": batch.pms,
                      "property_id": plan["pilot_verification_scope"]["property_id"],
                      "currency": item.currency, "stay_date": item.date,
                      "price_basis": "nightly"},
            "request": request, "request_hash": _digest(request),
            "after_snapshot_path": plan["pilot_scope"]["after_snapshot_path"],
            "window_start": start.isoformat(), "window_end": end.isoformat(),
            **{flag: False for flag in _FALSE_FLAGS},
        }
        if (packet._data != _canonical(expected) or data != expected
            or packet.packet_hash != _digest(expected)
            or packet.plan_hash != package.plan_hash or packet.entry_hash != package.entry_hash
            or packet.request_hash != expected["request_hash"]):
            raise ValueError()
        return expected
    except Exception:
        raise PilotLiveApprovalError("approval-packet-blocked") from None


def check_pilot_decision_binding(
    *, packet: PilotDecisionPacket, package: PilotApprovalPackage,
    reason: str, route: PilotWhatsAppRoute,
) -> dict:
    """Rebuild all packet fields and require an open host-clock window."""
    data = _bound_packet(packet=packet, package=package, reason=reason, route=route)
    if not _time(data["window_start"]) <= _utc_now() < _time(data["window_end"]):
        raise PilotLiveApprovalError("approval-packet-blocked")
    return data


def render_pilot_live_approval_request(
    *, packet: PilotDecisionPacket, package: PilotApprovalPackage,
    reason: str, route: PilotWhatsAppRoute,
) -> str:
    """Prepare the exact owner-facing request without sending or approving.

    Omit private paths, route numbers, raw evidence and credentials. The caller
    still has to independently verify the original bounds and private inputs.
    """
    data = _bound_packet(packet=packet, package=package, reason=reason, route=route)
    now = _utc_now()
    if (now >= _time(data["window_end"])
        or _time(data["window_start"]) - now > timedelta(days=1)):
        raise PilotLiveApprovalError("approval-packet-blocked")
    scope = data["scope"]
    item = data["request"]["body"]["overrides"][0]
    return (
        f"Approve one supervised PriceLabs min/max-only attempt for {scope['stay_date']}: "
        f"listing {scope['listing_id']}, PMS {scope['pms']}, Nowistay property {scope['property_id']}, "
        f"nightly {scope['currency']} minimum {item['min_price']} / maximum {item['max_price']}.\n"
        f"Dispatch window (UTC): {data['window_start']} to {data['window_end']} (end excluded).\n"
        f"Packet: {packet.packet_hash}\nPlan: {packet.plan_hash}\n"
        f"Plan approval entry: {packet.entry_hash}\nRequest: {packet.request_hash}\n"
        f"Execution: {packet.execution_id}\n"
        "One attempt only. Results require manual review. No retry, rollback, other date, "
        "availability change or unattended automation is authorized. "
        "Reply in this existing direct chat during the dispatch window with exactly:\n"
        f"{pilot_live_approval_command(packet)}"
    )


@dataclass(frozen=True)
class PilotLiveApproval:
    _data: bytes
    approval_hash: str
    message_key: str

    def as_dict(self) -> dict:
        return _loads(self._data)


class PilotLiveApprovalStore:
    """Shared private root; consumption precedes reads, survives restarts.

    Reuse journal descriptor anchoring, private single-link files, exclusive
    writes, flock and fsync. Retain partial records; never free a decision for
    replay. A consumed decision cannot authorize retry, rollback or another
    packet/date/window. The store itself provides no transport authentication.
    """

    def __init__(self, root: str | Path, *, native_effects=None):
        try:
            self._storage = PilotExecutionJournal(root, native_effects=native_effects)
            self.root = self._storage.root
        except Exception:
            raise PilotLiveApprovalError("approval-storage-blocked") from None

    @staticmethod
    def _read(root_fd: int, name: str) -> dict:
        data = _private_file(root_fd, name)
        record = _loads(data)
        if type(record) is not dict or data != _canonical(record):
            raise ValueError()
        return record

    @staticmethod
    def _check_record(record: dict) -> None:
        keys = {"schema_version", "kind", "packet_hash", "plan_hash", "entry_hash",
                "request_hash", "execution_id", "stay_date", "route", "message_id",
                "message_key", "sent_at", "received_at", "consumed_at", "window_start",
                "window_end"}
        if (set(record) != keys or record["schema_version"] != SCHEMA
            or record["kind"] != "consumed-one-attempt"
            or any(type(record[k]) is not str or not _HASH.fullmatch(record[k])
                   for k in ("packet_hash", "plan_hash", "entry_hash", "request_hash", "message_key"))
            or type(record["execution_id"]) is not str
            or not _SAFE_ID.fullmatch(record["execution_id"])
            or type(record["message_id"]) is not str or not _MESSAGE_ID.fullmatch(record["message_id"])
            or parse_date(record["stay_date"], "stay_date").isoformat() != record["stay_date"]
            or record["message_key"] != _digest({"channel": "whatsapp", "message_id": record["message_id"]})):
            raise ValueError()
        route = record["route"]
        checked_route = PilotWhatsAppRoute(**{k: route[k] for k in (
            "account_id", "agent_id", "sender_e164", "receiver_e164")}).as_dict()
        if (route != checked_route
            or not _time(record["window_start"]) <= _time(record["sent_at"])
                <= _time(record["received_at"]) <= _time(record["consumed_at"])
                < _time(record["window_end"])):
            raise ValueError()

    def consume(
        self, *, packet: PilotDecisionPacket, package: PilotApprovalPackage,
        reason: str, route: PilotWhatsAppRoute, message: PilotInboundWhatsAppMessage,
        before_consume: Callable[[], None] | None = None,
    ) -> PilotLiveApproval:
        """Admit one trusted direct message, then durably consume it once."""
        try:
            data = check_pilot_decision_binding(packet=packet, package=package, reason=reason, route=route)
            current = _utc_now()
            if (type(message) is not PilotInboundWhatsAppMessage
                or type(message.message_id) is not str or not _MESSAGE_ID.fullmatch(message.message_id)
                or message.chat_kind != "direct" or message.from_me is not False
                or message.forwarded is not False
                or any(getattr(message, k) != getattr(route, k) for k in route.__dict__)
                or message.chat_sender_e164 != route.sender_e164
                or type(message.text) is not str or message.text != pilot_live_approval_command(packet)
                or any(type(t) is not datetime or t.tzinfo is None or t.utcoffset() is None
                       for t in (message.sent_at, message.received_at))
                or not _time(data["window_start"]) <= message.sent_at
                    <= message.received_at <= current < _time(data["window_end"])):
                raise ValueError()
            record = {
                "schema_version": SCHEMA, "kind": "consumed-one-attempt",
                "packet_hash": packet.packet_hash, "plan_hash": packet.plan_hash,
                "entry_hash": packet.entry_hash, "request_hash": packet.request_hash,
                "execution_id": packet.execution_id, "stay_date": data["scope"]["stay_date"],
                "route": route.as_dict(), "message_id": message.message_id,
                "message_key": _digest({"channel": "whatsapp", "message_id": message.message_id}),
                "sent_at": message.sent_at.astimezone(timezone.utc).isoformat(),
                "received_at": message.received_at.astimezone(timezone.utc).isoformat(),
                "consumed_at": current.isoformat(),
                "window_start": data["window_start"], "window_end": data["window_end"],
            }
            self._check_record(record)
        except Exception:
            raise PilotLiveApprovalError("approval-message-blocked") from None
        try:
            with self._storage._locked() as root_fd:
                for name in os.listdir(root_fd):
                    if not name.startswith("approval_") or not name.endswith(".json"):
                        continue
                    prior = self._read(root_fd, name)
                    self._check_record(prior)
                    if name != "approval_" + prior["message_key"] + ".json":
                        raise ValueError()
                    if any(prior[k] == record[k] for k in (
                            "message_key", "packet_hash", "plan_hash", "execution_id")):
                        raise ValueError()
                # Directory entry, locking and scans can be slow even though
                # lock contention fails immediately. Admit and timestamp the
                # decision using a fresh clock while holding the storage lock.
                if before_consume is not None:
                    before_consume()
                if os.environ.get("RATELETTE_PILOT_ALLOWED_STAY_DATE") != record["stay_date"]:
                    raise ValueError()
                # A private current-owner read can itself wait. Timestamp and
                # check the packet window after it, immediately before writing.
                record["consumed_at"] = _utc_now().isoformat()
                self._check_record(record)
                self._storage._write_new(root_fd, "approval_" + record["message_key"] + ".json", record)
            return PilotLiveApproval(_canonical(record), _digest(record), record["message_key"])
        except Exception:
            raise PilotLiveApprovalError("approval-consumed-or-unresolved") from None

    def assert_consumed(self, approval: PilotLiveApproval) -> dict:
        try:
            if type(approval) is not PilotLiveApproval:
                raise ValueError()
            record = approval.as_dict()
            self._check_record(record)
            if (approval._data != _canonical(record) or approval.approval_hash != _digest(record)
                or approval.message_key != record["message_key"]):
                raise ValueError()
            with self._storage._locked() as root_fd:
                saved = self._read(root_fd, "approval_" + approval.message_key + ".json")
                if saved != record:
                    raise ValueError()
            return record
        except Exception:
            raise PilotLiveApprovalError("approval-record-unresolved") from None

    def retain_before(self, *, approval: PilotLiveApproval, before: CollectedPilotEvidence) -> None:
        """Persist the exact before packet prior to reserving the writer journal."""
        self.assert_consumed(approval)
        try:
            if type(before) is not CollectedPilotEvidence:
                raise ValueError()
            record = {"schema_version": SCHEMA, "kind": "before",
                      "approval_hash": approval.approval_hash,
                      "collection_hash": before.record_hash, "collection": before.as_dict()}
            with self._storage._locked() as root_fd:
                self._storage._write_new(root_fd, "before_" + approval.message_key + ".json", record)
        except Exception:
            raise PilotLiveApprovalError("approval-before-unresolved") from None

    def bind_execution(self, *, approval: PilotLiveApproval, handle: PilotExecutionHandle,
                       before: CollectedPilotEvidence) -> None:
        record = self.assert_consumed(approval)
        try:
            if (type(handle) is not PilotExecutionHandle or type(before) is not CollectedPilotEvidence
                or handle.plan_hash != record["plan_hash"] or handle.execution_id != record["execution_id"]):
                raise ValueError()
            binding = {"schema_version": SCHEMA, "kind": "execution",
                       "approval_hash": approval.approval_hash,
                       "collection_hash": before.record_hash, "handle": handle.__dict__}
            with self._storage._locked() as root_fd:
                retained = self._read(root_fd, "before_" + approval.message_key + ".json")
                if (retained["approval_hash"] != approval.approval_hash
                    or retained["collection_hash"] != before.record_hash
                    or retained["collection"] != before.as_dict()):
                    raise ValueError()
                self._storage._write_new(root_fd, "binding_" + approval.message_key + ".json", binding)
        except Exception:
            raise PilotLiveApprovalError("approval-execution-unresolved") from None

    def assert_execution(self, *, approval: PilotLiveApproval, handle: PilotExecutionHandle,
                         before: CollectedPilotEvidence) -> None:
        self.assert_consumed(approval)
        try:
            if type(handle) is not PilotExecutionHandle or type(before) is not CollectedPilotEvidence:
                raise ValueError()
            with self._storage._locked() as root_fd:
                saved = self._read(root_fd, "binding_" + approval.message_key + ".json")
                retained = self._read(root_fd, "before_" + approval.message_key + ".json")
            if (saved != {"schema_version": SCHEMA, "kind": "execution",
                          "approval_hash": approval.approval_hash,
                          "collection_hash": before.record_hash, "handle": handle.__dict__}
                or retained != {"schema_version": SCHEMA, "kind": "before",
                                "approval_hash": approval.approval_hash,
                                "collection_hash": before.record_hash, "collection": before.as_dict()}):
                raise ValueError()
        except Exception:
            raise PilotLiveApprovalError("approval-execution-unresolved") from None
