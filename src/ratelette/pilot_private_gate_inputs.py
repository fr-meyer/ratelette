"""Bind separately pinned private inputs to the read-only one-date gate assembly."""
from __future__ import annotations

from datetime import datetime

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_collection import CollectedPilotEvidence
from ratelette.pilot_evidence_reader import PrivatePilotEvidenceBundle
from ratelette.pilot_gate_assembly import (
    PreparedPilotGateReport, assemble_pilot_gate_report,
)
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pilot_safety_reader import PrivatePilotSafetyReport
from ratelette.pricelabs_writer import PriceLabsClearFinalPriceKeepMinMaxBatch


class PilotPrivateInputsError(ValueError):
    """Safe category only; no private evidence or paths in messages."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def assemble_pilot_gate_from_private_inputs(
    *, package: PilotApprovalPackage,
    batch: PriceLabsClearFinalPriceKeepMinMaxBatch,
    before: CollectedPilotEvidence,
    safety: PrivatePilotSafetyReport,
    evidence: PrivatePilotEvidenceBundle,
    now: datetime | None = None,
) -> PreparedPilotGateReport:
    """Bind pinned safety and evidence snapshots before in-memory gate assembly.

    The separate trusted channel must have supplied the exact hashes and
    bound safety report/plan pair to the respective private readers. This
    function cannot authenticate that channel or grant execution authority.
    """
    try:
        if (type(package) is not PilotApprovalPackage
            or type(safety) is not PrivatePilotSafetyReport
            or type(evidence) is not PrivatePilotEvidenceBundle):
            raise ValueError()
        report = safety.report()
        plan = package.plan()
        if (safety.bound_plan_hash != package.plan_hash
            or safety.plan_id != plan["id"]
            or report["plan_id"] != safety.plan_id
            or plan_hash(report) != safety.report_hash):
            raise ValueError()
        return assemble_pilot_gate_report(
            package=package, batch=batch, before=before,
            safety_report=report, evidence_bundle=evidence.bundle(), now=now,
        )
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError,
            RecursionError):
        raise PilotPrivateInputsError("pilot-private-inputs-blocked") from None
