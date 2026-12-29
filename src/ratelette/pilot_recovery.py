"""Assess supplied pilot evidence for recovery review; never authorize a write."""
from __future__ import annotations

from typing import Any

from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal, PilotJournalError
from ratelette.pilot_verification import (
    MAX_AFTER_AGE, _Blocked, _money, _override, _seal, _time,
    _verification_now, build_pilot_readback_report,
)

SCHEMA = "ratelette.pilot_recovery_assessment/v1"


def _before_bounds(bundle, *, scope, currency, dispatch, pricelabs_before):
    """Accept only an explicit, existing, fixed min/max-only override."""
    try:
        rows = bundle["overrides"]
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError()
        row = rows[0]
        required = {"date", "min_price", "min_price_type", "max_price", "max_price_type"}
        optional = {"currency", "observed_at", "price", "price_type"}
        if not required <= set(row) or not set(row) <= required | optional:
            raise ValueError()
        # A final-price value or unknown additional control cannot be recreated
        # safely from a min/max-only recovery candidate.
        if "price" in row and (isinstance(row["price"], bool) or row["price"] not in (None, 0, "0")):
            raise ValueError()
        minimum, maximum = _money(row["min_price"]), _money(row["max_price"])
        if minimum > maximum:
            raise ValueError()
        pl_row = pricelabs_before["items"][0]
        _override(bundle, scope=scope, currency=currency, minimum=minimum, maximum=maximum,
                  pricelabs_row=pl_row, receipt=dispatch - MAX_AFTER_AGE, now=dispatch)
        if _time(bundle["observed_at"]) < max(_time(pricelabs_before["observed_at"]), _time(pl_row["observed_at"])):
            raise ValueError()
        return minimum, maximum
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
        raise _Blocked("before-overrides-invalid") from None


def build_pilot_recovery_assessment(
    *, journal: PilotExecutionJournal, handle: PilotExecutionHandle, approved_plan: dict[str, Any],
    pricelabs_before: dict[str, Any], nowistay_before: dict[str, Any],
    pricelabs_after: dict[str, Any], nowistay_after: dict[str, Any],
    override_before: dict[str, Any], override_after: dict[str, Any],
    nowistay_sources: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Recompute readback checks and prepare at most a separately reviewed candidate.

    The before-override digest must have been bound into the owner-approved
    plan before reservation. Neither an assessment nor that original approval
    grants authority to execute recovery. Trusted collection and persistence
    remain responsibilities of a future reviewed integration.
    """
    report = {"schema_version": SCHEMA, "checked_at": _verification_now().isoformat(),
              "mode": "evidence-only", "status": "investigation-required", "blocking_codes": [],
              "recovery_review_required": True, "review_candidate": None,
              "writes_enabled": False, "provider_writes_enabled": False,
              "rollback_authorized": False, "automatic_rollback_allowed": False,
              "automatic_retry_allowed": False, "live_pilot_complete": False, "automation_ready": False}
    try:
        if type(journal) is not PilotExecutionJournal or type(handle) is not PilotExecutionHandle:
            raise _Blocked("journal-invalid")
        try:
            saved = journal.inspect(handle)
        except PilotJournalError:
            raise _Blocked("journal-unresolved") from None
        approved_plan, approved_hash = _seal(approved_plan)
        intent = saved["intent"]
        if not isinstance(approved_plan, dict) or approved_hash != intent["plan_hash"]:
            raise _Blocked("approved-plan-mismatch")
        report.update(execution_id=handle.execution_id, plan_hash=handle.plan_hash,
                      intent_hash=handle.intent_hash, transport_phase=saved["phase"])
        if saved["phase"] != "accepted-unverified":
            raise _Blocked("transport-unresolved")
        originals = {"pricelabs_before": pricelabs_before, "nowistay_before": nowistay_before,
                     "pricelabs_after": pricelabs_after, "nowistay_after": nowistay_after,
                     "override_before": override_before, "override_after": override_after}
        sealed = {key: _seal(value) for key, value in originals.items()}
        evidence = {key: value[0] for key, value in sealed.items()}
        hashes = {key: value[1] for key, value in sealed.items()}
        rollback_scope = approved_plan.get("pilot_rollback_scope")
        if (not isinstance(rollback_scope, dict)
            or set(rollback_scope) != {"policy", "before_override_hash"}
            or rollback_scope.get("policy") != "restore-existing-minmax-only"
            or rollback_scope.get("before_override_hash") != hashes["override_before"]):
            raise _Blocked("approved-rollback-scope-mismatch")
        inputs = {key: evidence[key] for key in originals if key != "override_before"}
        verification = build_pilot_readback_report(journal=journal, handle=handle,
                                                  approved_plan=approved_plan,
                                                  nowistay_sources=nowistay_sources,
                                                  **inputs)
        report["verification_status"] = verification["status"]
        report["verification_blocking_codes"] = verification["blocking_codes"]
        matched = verification["status"] == "after-state-matched"
        # This single mismatch is checked last by the verifier: provider scope,
        # freshness, original price basis, restrictions and applied bounds have
        # already passed. Other failures never yield a recovery candidate.
        if not matched and verification["blocking_codes"] != ["downstream-price-mismatch"]:
            report["blocking_codes"] = verification["blocking_codes"]
            return report
        scope = {"listing_id": intent["scope"]["listing_id"], "pms": intent["scope"]["pms"],
                 "property_id": approved_plan["pilot_verification_scope"]["property_id"],
                 "stay_date": intent["scope"]["exact_dates"][0]}
        applied = intent["request"]["body"]["overrides"][0]
        minimum, maximum = _before_bounds(evidence["override_before"], scope=scope,
            currency=applied["currency"], dispatch=_time(saved["dispatch"]["recorded_at"]),
            pricelabs_before=evidence["pricelabs_before"])
        report.update(scope=scope, currency=applied["currency"], snapshot_hashes=hashes)
        if matched:
            report.update(status="no-recovery-indicated", recovery_review_required=False)
        elif minimum == _money(applied["min_price"]) and maximum == _money(applied["max_price"]):
            report["blocking_codes"] = ["unchanged-bounds-no-restore-candidate"]
        else:
            report.update(status="recovery-review-needed", review_candidate={
                "operation": "restore-existing-minmax-only", "scope": scope,
                "currency": applied["currency"], "min_price": str(minimum), "max_price": str(maximum),
                "update_children": False, "fixed_final_price": None,
                "before_override_hash": hashes["override_before"], "current_override_hash": hashes["override_after"],
                "requires_fresh_provider_readback": True, "requires_new_exact_owner_approval": True,
            })
    except _Blocked as exc:
        report["blocking_codes"] = [str(exc)]
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
        report["blocking_codes"] = ["invalid-evidence"]
    return report
