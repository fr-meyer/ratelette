"""Construct the one-date min/max pilot request bound by an approved plan."""
from __future__ import annotations

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_journal import _canonical, _digest
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
    has_fixed_final_price_evidence,
)


class PilotExactBatchError(ValueError):
    """Safe category only; never include private plan or request contents."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def build_pilot_exact_minmax_batch(
    *, package: PilotApprovalPackage, reason: str,
) -> PriceLabsClearFinalPriceKeepMinMaxBatch:
    """Reconstruct one approved wire request; grant no execution authority.

    The reason is part of the hash-pinned request and must come from the exact
    owner execution package. The package hashes and approver must already
    have been checked against a separate trusted channel. The returned batch
    still requires before admission, a live gate, and journal reservation.
    """
    try:
        if (type(package) is not PilotApprovalPackage
            or type(reason) is not str or not reason.strip()
            or not reason.isascii() or len(reason) > 256):
            raise ValueError()
        plan, entry = package.plan(), package.approval_entry()
        if (type(plan) is not dict or plan_hash(plan) != package.plan_hash
            or plan_hash(entry.as_dict()) != package.entry_hash
            or entry.plan_id != plan.get("id")
            or entry.plan_hash != package.plan_hash
            or entry.decision != "approved"
            or not entry.approver or not entry.evidence_refs
            or plan.get("mode") != "review-only"
            or plan.get("writes_enabled") is not False
            or plan.get("approval_status") != "reviewable"
            or plan.get("approval_blockers") != []):
            raise ValueError()
        changes, scope = plan["changes"], plan["pilot_scope"]
        verification = plan["pilot_verification_scope"]
        if (type(changes) is not list or len(changes) != 1
            or type(changes[0]) is not dict or type(scope) is not dict
            or type(verification) is not dict
            or type(verification.get("property_id")) is not str
            or not verification["property_id"].isdigit()
            or verification.get("price_basis") != "nightly"):
            raise ValueError()
        change = changes[0]
        if (has_fixed_final_price_evidence(change)
            or any(key in change for key in (
                "min_price", "local_min_eur", "max_price", "local_max_eur"))
            or type(change.get("local_min")) not in (int, float, str)
            or type(change.get("local_max")) not in (int, float, str)
            or any(type(change.get(key)) is not str or not change[key].strip()
                   for key in ("listing_id", "stay_date", "currency"))
            or type(scope.get("pms")) is not str or not scope["pms"].strip()
            or type(scope.get("after_snapshot_path")) is not str
            or not scope["after_snapshot_path"].strip()):
            raise ValueError()
        item = PriceLabsClearFinalPriceKeepMinMaxOverride(
            date=change["stay_date"], currency=change["currency"],
            min_price=change["local_min"], max_price=change["local_max"],
            reason=reason)
        if (not item.min_price.is_finite() or not item.max_price.is_finite()
            or not 0 < item.min_price <= item.max_price):
            raise ValueError()
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id=change["listing_id"], pms=scope["pms"],
            overrides=[item])
        request = {"method": "POST", "path": batch.path(),
                   "body": batch.as_body()}
        expected_scope = {
            "provider": "pricelabs", "listing_id": batch.listing_id,
            "pms": batch.pms, "exact_dates": batch.dates(),
            "max_dates": 1, "request_hash": _digest(request),
            "after_snapshot_path": scope["after_snapshot_path"],
        }
        if (_canonical(scope) != _canonical(expected_scope)
            or type(scope["max_dates"]) is not int
            or scope["max_dates"] != 1):
            raise ValueError()
        return batch
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError,
            RecursionError):
        raise PilotExactBatchError("pilot-exact-batch-blocked") from None
