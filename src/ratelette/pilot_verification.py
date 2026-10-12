"""Compare supplied pilot readbacks; no provider call or execution authority."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from ratelette.pilot_journal import PilotExecutionJournal, PilotExecutionHandle, PilotJournalError
from ratelette.pricelabs_writer import (
    MINMAX_FLOOR_CLAMP_VERIFIED, MINMAX_READBACK_VERIFIED,
    classify_minmax_only_readback,
)
from ratelette.ranges import parse_money

SCHEMA = "ratelette.pilot_readback_verification/v1"
OVERRIDE_SCHEMA = "ratelette.pricelabs.override_readback/v1"
MAX_AFTER_AGE = timedelta(minutes=5)
MAX_BEFORE_AGE = timedelta(minutes=10)
_MAX_EVIDENCE_BYTES = 2_000_000
_NOWISTAY_SOURCES = frozenset({"nowistay-public-rest", "nowistay-readonly"})


class _Blocked(ValueError):
    pass


def _verification_now() -> datetime:
    return datetime.now(timezone.utc)


def _seal(value: Any):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > _MAX_EVIDENCE_BYTES:
        raise _Blocked("evidence-too-large")
    return json.loads(data), hashlib.sha256(data).hexdigest()


def _time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError()
    # Python 3.10's fromisoformat() does not accept the ISO 8601 UTC suffix.
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError()
    return stamp


def _money(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise ValueError()
    amount = parse_money(value, "price")
    if not amount.is_finite() or amount <= 0:
        raise ValueError()
    return amount


def _state(
    state, *, provider, scope, currency, dispatch, receipt, now, after,
    expected_source=None,
):
    code = provider + ("-after-invalid" if after else "-before-invalid")
    try:
        if provider == "pricelabs":
            expected_source = "pricelabs-readonly"
        elif expected_source not in _NOWISTAY_SOURCES:
            raise ValueError()
        if (not isinstance(state, dict) or state.get("schema_version") != "ratelette." + provider + ".current_state/v1"
            or state.get("listing_id") != scope["listing_id"] or state.get("property_id") != scope["property_id"]
            or state.get("source") != expected_source or state.get("errors") != []):
            raise ValueError()
        if provider == "pricelabs" and (state.get("pms") != scope["pms"] or state.get("mode") != "read-only"
                                       or state.get("writes_enabled") is not False):
            raise ValueError()
        if any(key in state and state[key] is not False for key in ("writes_enabled", "provider_writes_enabled", "isError")):
            raise ValueError()
        items = state.get("items")
        if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
            raise ValueError()
        row = items[0]
        if (row.get("listing_id") != scope["listing_id"] or row.get("stay_date") != scope["stay_date"]
            or row.get("currency") != currency or row.get("source") != expected_source
            or not isinstance(row.get("evidence_ref"), str) or not row["evidence_ref"].strip()):
            raise ValueError()
        if provider == "pricelabs" and row.get("pms") != scope["pms"]:
            raise ValueError()
        top_at, row_at = _time(state.get("observed_at")), _time(row.get("observed_at"))
        if row_at > top_at:
            raise ValueError()
        for stamp in (top_at, row_at):
            if after:
                if stamp < receipt or stamp < dispatch or stamp > now or now - stamp > MAX_AFTER_AGE:
                    raise ValueError()
            elif stamp > dispatch or dispatch - stamp > MAX_BEFORE_AGE:
                raise ValueError()
        _money(row.get("price"))
        if provider == "nowistay" and (type(row.get("available")) is not bool
            or type(row.get("min_stay")) is not int or row["min_stay"] < 1):
            raise ValueError()
        if provider == "nowistay" and row.get("raw_status") is not None:
            status = row["raw_status"]
            if not isinstance(status, str) or status.strip().lower() not in ("open", "available", "free"):
                raise ValueError()
        return row, top_at, row_at
    except (ValueError, TypeError, KeyError, ArithmeticError):
        raise _Blocked(code) from None


def _override(bundle, *, scope, currency, minimum, maximum, pricelabs_row, receipt, now):
    try:
        if (not isinstance(bundle, dict) or bundle.get("schema_version") != OVERRIDE_SCHEMA
            or bundle.get("listing_id") != scope["listing_id"] or bundle.get("pms") != scope["pms"]
            or bundle.get("property_id") != scope["property_id"] or bundle.get("currency") != currency
            or bundle.get("source") != "pricelabs-readonly" or bundle.get("mode") != "read-only"
            or bundle.get("writes_enabled") is not False or bundle.get("errors") != []
            or not isinstance(bundle.get("evidence_ref"), str) or not bundle["evidence_ref"].strip()):
            raise ValueError()
        if any(key in bundle and bundle[key] is not False for key in ("provider_writes_enabled", "isError")):
            raise ValueError()
        stamp = _time(bundle.get("observed_at"))
        if not receipt <= stamp <= now or now - stamp > MAX_AFTER_AGE:
            raise ValueError()
        rows = bundle.get("overrides")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError()
        row = rows[0]
        listing = bundle.get("listing_price_row")
        required = {"date", "min_price", "min_price_type", "max_price", "max_price_type"}
        money_fields = {"price", "final_price", "listing_price", "final", "listing_override",
                        "computed_price", "customized_price", "recommended_price", "unclamped_price",
                        "price_before_minmax", "price_before_min_max"}
        allowed = required | {"currency", "observed_at", "price_type"} | money_fields
        listing_required = {"date", "currency", "price"}
        listing_allowed = listing_required | {"observed_at"} | money_fields
        # Additional controls invalidate this min/max-only certification even
        # when false/null or when both providers happen to show matching prices.
        if (not required <= set(row) or not set(row) <= allowed
            or not isinstance(listing, dict) or not listing_required <= set(listing)
            or not set(listing) <= listing_allowed):
            raise ValueError()
        if (row.get("date") != scope["stay_date"] or row.get("min_price_type") != "fixed"
            or row.get("max_price_type") != "fixed" or row.get("price_type") not in (None, "")
            or _money(row.get("min_price")) != minimum or _money(row.get("max_price")) != maximum
            or ("currency" in row and row["currency"] != currency)):
            raise ValueError()
        if (not isinstance(listing, dict) or listing.get("date") != scope["stay_date"]
            or listing.get("currency") != currency or _money(listing.get("price")) != _money(pricelabs_row["price"])):
            raise ValueError()
        for data in (row, listing):
            if "observed_at" in data:
                row_at = _time(data["observed_at"])
                if not receipt <= row_at <= stamp or now - row_at > MAX_AFTER_AGE:
                    raise ValueError()
        # Check every recognized money alias so an invalid hidden breakdown
        # field cannot be ignored by a first-present classifier lookup.
        for data in (row, listing):
            for key in ("price", "final_price", "listing_price", "final", "listing_override", "computed_price",
                        "customized_price", "recommended_price", "unclamped_price", "price_before_minmax", "price_before_min_max"):
                if key in data and data[key] is not None:
                    if key == "price" and data is row and data[key] in (0, "0") and not isinstance(data[key], bool):
                        continue
                    _money(data[key])
        if any(row.get(key) is not None for key in ("final_price", "listing_price", "final", "listing_override")):
            raise _Blocked("pricelabs-override-ambiguous")
        for keys in (("final_price", "final", "listing_override", "listing_price"),
                     ("customized_price", "computed_price", "recommended_price", "unclamped_price", "price_before_minmax", "price_before_min_max")):
            sources = (listing,) if keys[0] == "final_price" else (row, listing)
            values = {_money(data[key]) for data in sources for key in keys if data.get(key) is not None}
            if len(values) > 1:
                raise _Blocked("pricelabs-override-ambiguous")
        classification = classify_minmax_only_readback(override_row=row, listing_price_row=listing)
        if classification.status not in (MINMAX_READBACK_VERIFIED, MINMAX_FLOOR_CLAMP_VERIFIED):
            raise _Blocked("pricelabs-override-ambiguous")
        effective = classification.final_price
        if effective is None or not minimum <= effective <= maximum:
            raise _Blocked("pricelabs-final-price-unproven")
        if classification.status == MINMAX_FLOOR_CLAMP_VERIFIED:
            if (effective != minimum or classification.computed_price is None
                or not classification.computed_price < minimum
                or _money(pricelabs_row["price"]) not in (effective, classification.computed_price)):
                raise _Blocked("pricelabs-final-price-unproven")
        elif effective != _money(pricelabs_row["price"]):
            raise _Blocked("pricelabs-final-price-unproven")
        return effective, classification.status, stamp
    except _Blocked:
        raise
    except (ValueError, TypeError, KeyError, ArithmeticError):
        raise _Blocked("pricelabs-overrides-invalid") from None


def build_pilot_readback_report(
    *, journal: PilotExecutionJournal, handle: PilotExecutionHandle, approved_plan: dict[str, Any],
    pricelabs_before: dict[str, Any], nowistay_before: dict[str, Any],
    pricelabs_after: dict[str, Any], nowistay_after: dict[str, Any], override_after: dict[str, Any],
    nowistay_sources: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Read the sealed journal and compare trusted, already collected evidence.

    This is an observation report, not execution authorization, authenticated
    evidence collection, proof of causality, or completion of the pilot gate.
    """
    now = _verification_now()
    report = {"schema_version": SCHEMA, "checked_at": now.isoformat(), "mode": "evidence-only",
              "status": "blocked", "blocking_codes": [], "writes_enabled": False,
              "provider_writes_enabled": False, "automatic_retry_allowed": False,
              "live_pilot_complete": False, "automation_ready": False,
              "after_state_matched": False, "downstream_price_change_observed": False,
              "changed_price_propagation_proven": False}
    try:
        if type(journal) is not PilotExecutionJournal or type(handle) is not PilotExecutionHandle:
            raise _Blocked("journal-invalid")
        if nowistay_sources is None:
            before_source = (
                nowistay_before.get("source")
                if isinstance(nowistay_before, dict)
                else None
            )
            after_source = (
                nowistay_after.get("source")
                if isinstance(nowistay_after, dict)
                else None
            )
            nowistay_sources = {
                "before": (
                    before_source
                    if before_source in _NOWISTAY_SOURCES
                    else "nowistay-public-rest"
                ),
                "after": (
                    after_source
                    if after_source in _NOWISTAY_SOURCES
                    else "nowistay-public-rest"
                ),
            }
        if (
            not isinstance(nowistay_sources, dict)
            or set(nowistay_sources) != {"before", "after"}
            or any(source not in _NOWISTAY_SOURCES for source in nowistay_sources.values())
        ):
            raise _Blocked("nowistay-source-contract-invalid")
        try:
            saved = journal.inspect(handle)
        except PilotJournalError:
            raise _Blocked("journal-unresolved") from None
        if saved["phase"] != "accepted-unverified":
            raise _Blocked("transport-unresolved")
        intent, dispatch_record, receipt_record = saved["intent"], saved["dispatch"], saved["receipt"]
        approved_plan, approved_hash = _seal(approved_plan)
        if not isinstance(approved_plan, dict) or approved_hash != intent["plan_hash"]:
            raise _Blocked("approved-plan-mismatch")
        verification_scope = approved_plan.get("pilot_verification_scope")
        if (not isinstance(verification_scope, dict) or set(verification_scope) != {"property_id", "price_basis"}
            or verification_scope.get("price_basis") != "nightly"
            or not isinstance(verification_scope.get("property_id"), str)
            or not verification_scope["property_id"].isascii() or not verification_scope["property_id"].isdecimal()
            or int(verification_scope["property_id"]) < 1):
            raise _Blocked("approved-verification-scope-missing")
        scope = {"listing_id": intent["scope"]["listing_id"], "pms": intent["scope"]["pms"],
                 "property_id": verification_scope["property_id"], "stay_date": intent["scope"]["exact_dates"][0]}
        request_row = intent["request"]["body"]["overrides"][0]
        currency = request_row["currency"]
        minimum, maximum = _money(request_row["min_price"]), _money(request_row["max_price"])
        dispatch, receipt = _time(dispatch_record["recorded_at"]), _time(receipt_record["recorded_at"])
        if not _time(intent["approved_at"]) <= _time(intent["recorded_at"]) <= dispatch <= receipt <= now:
            raise _Blocked("execution-time-invalid")
        evidence = {"pricelabs-before": pricelabs_before, "nowistay-before": nowistay_before,
                    "pricelabs-after": pricelabs_after, "nowistay-after": nowistay_after, "overrides-after": override_after}
        sealed = {key: _seal(value) for key, value in evidence.items()}
        evidence = {key: value[0] for key, value in sealed.items()}
        hashes = {key: value[1] for key, value in sealed.items()}
        override_after = evidence["overrides-after"]
        rows = {}
        times = {}
        for provider in ("pricelabs", "nowistay"):
            for after in (False, True):
                key = provider + ("-after" if after else "-before")
                rows[key], top_at, row_at = _state(evidence[key], provider=provider, scope=scope, currency=currency,
                    dispatch=dispatch, receipt=receipt, now=now, after=after,
                    expected_source=(nowistay_sources["after" if after else "before"]
                                     if provider == "nowistay" else None))
                times[key] = (top_at, row_at)
        before, after = rows["nowistay-before"], rows["nowistay-after"]
        if before["available"] is not True:
            raise _Blocked("pilot-date-not-open")
        if before["available"] != after["available"] or before["min_stay"] != after["min_stay"]:
            raise _Blocked("restrictions-changed")
        if _money(rows["pricelabs-before"]["price"]) != _money(before["price"]):
            raise _Blocked("before-price-basis-mismatch")
        effective, classification, override_at = _override(override_after, scope=scope, currency=currency,
            minimum=minimum, maximum=maximum, pricelabs_row=rows["pricelabs-after"], receipt=receipt, now=now)
        if min(times["nowistay-after"]) < max(*times["pricelabs-after"], override_at):
            raise _Blocked("downstream-observed-too-early")
        if _money(after["price"]) != effective:
            raise _Blocked("downstream-price-mismatch")
        changed = _money(before["price"]) != _money(after["price"])
        report.update({"status": "after-state-matched", "after_state_matched": True,
            "classification": "price-change-observed" if changed else "unchanged-price-rehearsal",
            "downstream_price_change_observed": changed, "restrictions_unchanged": True,
            "scope": scope, "currency": currency, "execution_id": handle.execution_id,
            "plan_hash": handle.plan_hash, "intent_hash": handle.intent_hash,
            "snapshot_hashes": hashes, "pricelabs_readback_classification": classification,
            "expected_nightly_price": str(effective), "before_nightly_price": str(_money(before["price"])),
            "observed_nightly_price": str(_money(after["price"]))})
    except _Blocked as exc:
        report["blocking_codes"] = [str(exc)]
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
        report["blocking_codes"] = ["invalid-evidence"]
    return report
