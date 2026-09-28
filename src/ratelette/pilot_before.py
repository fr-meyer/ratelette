"""Read-only admission check for one collected pilot observation.

This does not create a write gate, reserve a journal, or send a request.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlencode

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_binding import PilotBindingError, _packet
from ratelette.pilot_collection import (
    CollectedPilotEvidence, NS_ENDPOINT, NOWISTAY_READONLY_SERVER,
    PL_ORIGIN, _canonical, _digest, quote_path_part,
)
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch, PriceLabsWriteValidationError,
    assert_no_existing_fixed_final_for_minmax_batch, first_present,
    has_fixed_final_price_evidence,
)
from ratelette.provider_preflight import check_provider_preflight
from ratelette.ranges import parse_money

_MAX_AGE_SECONDS = 600


class PilotBeforeError(ValueError):
    """Safe category only; never include private evidence or provider text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PilotBeforeCheck:
    plan_hash: str
    collection_hash: str
    completed_at: str
    stay_date: str
    # This check is evidence only. It is never write or recovery authority.
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    source_authentication_proven: bool = False
    automatic_retry_allowed: bool = False


def _route(packet: dict, *, listing: str, pms: str, property_id: str, day: str,
           started: datetime, completed: datetime) -> None:
    provenance = packet["provenance"]
    ns = provenance["nowistay"]
    params = {"property_id": int(property_id), "start_date": day, "end_date": day}
    expected_ns = {
        "provider": "nowistay", "endpoint": NS_ENDPOINT,
        "server": NOWISTAY_READONLY_SERVER, "tool": "get_calendar_ari",
        "params": params, "mode": "read-only", "writes_enabled": False,
        "origin_policy": "pinned-mcp-configuration",
    }
    if (type(ns) is not dict or set(ns) != set(expected_ns) | {"started_at", "completed_at"}
        or any(_canonical(ns[key]) != _canonical(value) for key, value in expected_ns.items())
        or type(ns["params"]["property_id"]) is not int):
        raise ValueError()
    ns_start, ns_end = datetime.fromisoformat(ns["started_at"]), datetime.fromisoformat(ns["completed_at"])
    if not started <= ns_start <= ns_end <= completed:
        raise ValueError()
    base = PL_ORIGIN + "/listings/" + quote_path_part(listing)
    expected = (
        (base, "GET", None, None, "listing_detail"),
        (PL_ORIGIN + "/listing_prices", "POST", None,
         {"listings": [{"pms": pms, "id": listing}]}, "listing_prices"),
        (base + "/overrides?" + urlencode({"pms": pms}), "GET",
         {"pms": pms}, None, "overrides"),
    )
    pl = provenance["pricelabs"]
    if type(pl) is not list or len(pl) != 3:
        raise ValueError()
    previous = ns_end
    for receipt, (endpoint, method, query, body, field) in zip(pl, expected):
        wanted = {
            "provider": "pricelabs", "origin_policy": "verified-https-no-redirect",
            "http_status": 200, "endpoint": endpoint, "method": method,
            "query": query, "body": body,
            "response_hash": _digest(packet["source_snapshots"]["pricelabs"][field]),
        }
        if (type(receipt) is not dict
            or set(receipt) != set(wanted) | {"started_at", "completed_at"}
            or any(_canonical(receipt[key]) != _canonical(value) for key, value in wanted.items())):
            raise ValueError()
        receipt_start = datetime.fromisoformat(receipt["started_at"])
        receipt_end = datetime.fromisoformat(receipt["completed_at"])
        if not previous <= receipt_start <= receipt_end <= completed:
            raise ValueError()
        previous = receipt_end


def check_pilot_before(
    *, package: PilotApprovalPackage, batch: PriceLabsClearFinalPriceKeepMinMaxBatch,
    before: CollectedPilotEvidence, now: datetime | None = None,
) -> PilotBeforeCheck:
    """Check exact package, request and fresh pinned read before reservation.

    The trusted caller must obtain the package hashes and approver through a
    separate owner channel and collect `before` through its configured reader.
    A passing check grants no authority to send a provider request.
    """
    try:
        if type(package) is not PilotApprovalPackage or type(batch) is not PriceLabsClearFinalPriceKeepMinMaxBatch:
            raise ValueError()
        current = now if now is not None else datetime.now(timezone.utc)
        if type(current) is not datetime or current.tzinfo is None or current.utcoffset() is None:
            raise ValueError()
        plan, entry = package.plan(), package.approval_entry()
        if type(plan) is not dict:
            raise ValueError()
        if (plan_hash(plan) != package.plan_hash
            or plan_hash(entry.as_dict()) != package.entry_hash
            or plan.get("id") != entry.plan_id or entry.plan_hash != package.plan_hash
            or entry.decision != "approved" or not entry.approver or not entry.evidence_refs
            or plan.get("mode") != "review-only" or plan.get("writes_enabled") is not False
            or plan.get("approval_status") != "reviewable" or plan.get("approval_blockers") != []
            or len(batch.overrides) != 1 or batch.update_children is not False):
            raise ValueError()
        item = batch.overrides[0]
        changes = plan.get("changes")
        if type(changes) is not list or len(changes) != 1 or type(changes[0]) is not dict:
            raise ValueError()
        change = changes[0]
        if (change.get("listing_id") != batch.listing_id or change.get("stay_date") != item.date
            or change.get("currency") != item.currency or has_fixed_final_price_evidence(change)
            or parse_money(first_present(change, ("min_price", "local_min", "local_min_eur")), "minimum") != item.min_price
            or parse_money(first_present(change, ("max_price", "local_max", "local_max_eur")), "maximum") != item.max_price):
            raise ValueError()
        request = {"method": "POST", "path": batch.path(), "body": batch.as_body()}
        scope = {
            "provider": "pricelabs", "listing_id": batch.listing_id, "pms": batch.pms,
            "exact_dates": [item.date], "max_dates": 1,
            "request_hash": _digest(request),
            "after_snapshot_path": plan["pilot_scope"]["after_snapshot_path"],
        }
        verification = plan["pilot_verification_scope"]
        if (not isinstance(verification, dict) or verification.get("price_basis") != "nightly"
            or type(verification.get("property_id")) is not str
            or not verification["property_id"].isdigit()
            or not isinstance(scope["after_snapshot_path"], str)
            or not scope["after_snapshot_path"].strip()
            or _canonical(plan["pilot_scope"]) != _canonical(scope)):
            raise ValueError()
        expected_packet_scope = {
            "listing_id": batch.listing_id, "pms": batch.pms,
            "property_id": verification["property_id"], "currency": item.currency,
            "stay_date": item.date,
        }
        packet, started, completed = _packet(
            before, phase="before", expected_scope=expected_packet_scope)
        if (not 0 <= (current - completed).total_seconds() <= _MAX_AGE_SECONDS
            or not 0 <= (current - started).total_seconds() <= _MAX_AGE_SECONDS):
            raise ValueError()
        _route(packet, listing=batch.listing_id, pms=batch.pms,
               property_id=verification["property_id"], day=item.date,
               started=started, completed=completed)
        provider = check_provider_preflight(
            nowistay_state=packet["nowistay_state"],
            pricelabs_state=packet["pricelabs_state"],
            listing_id=batch.listing_id, pms=batch.pms, exact_dates=[item.date],
            plan_currencies={item.date: item.currency},
            reference_date=current.astimezone(timezone.utc).date(), max_evidence_age_days=0)
        if not provider["ready"]:
            raise ValueError()
        override = packet["override_state"]
        if type(override) is not dict:
            raise ValueError()
        if (override.get("listing_id") != batch.listing_id or override.get("pms") != batch.pms
            or override.get("property_id") != verification["property_id"]
            or override.get("currency") != item.currency
            or override.get("source") != "pricelabs-readonly"
            or override.get("mode") != "read-only"
            or override.get("writes_enabled") is not False
            or override.get("errors") != []):
            raise ValueError()
        assert_no_existing_fixed_final_for_minmax_batch(batch, override["overrides"])
        return PilotBeforeCheck(
            plan_hash=package.plan_hash, collection_hash=before.record_hash,
            completed_at=packet["collection_completed_at"], stay_date=item.date)
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError,
            PilotBindingError, PriceLabsWriteValidationError):
        raise PilotBeforeError("before-admission-blocked") from None
