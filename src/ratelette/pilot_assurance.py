"""Compare redacted external observations with sealed evidence. No live actions."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone

from ratelette.pilot_after import assess_pilot_after_restart
from ratelette.pilot_archive import PilotEvidenceArchive, _digest, _freeze
from ratelette.pilot_downstream import PilotDownstreamAssessment
from ratelette.pilot_downstream_archive import (
    _name as _pair_name, _read_bound_downstream, inspect_sealed_pilot_downstream,
)
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal
from ratelette.pilot_recovery import _before_bounds
from ratelette.pilot_verification import MAX_AFTER_AGE, _money, _time

SCHEMA = "ratelette.pilot_assurance/v1"
_HOLDS = {
    "draft-ownership-unproven", "commit-unbound", "owner-revision-conflict",
    "partial-reversal", "bounds-changed", "guest-terms-mismatch",
    "guest-quote-mismatch", "observation-time-invalid", "invalid-observation",
}


@dataclass(frozen=True)
class PilotAssuranceAssessment:
    blocking_code: str
    hold_retained: bool = False
    status: str = "manual-review"
    manual_review_required: bool = True
    source_authentication_proven: bool = False
    writes_enabled: bool = False
    provider_writes_enabled: bool = False
    publication_authorized: bool = False
    automatic_retry_allowed: bool = False
    rollback_authorized: bool = False
    automatic_rollback_allowed: bool = False
    live_pilot_complete: bool = False
    automation_ready: bool = False


def _hash(value):
    return type(value) is str and re.fullmatch("[a-f0-9]{64}", value) is not None


def _hold(archive, journal, execution, immediate, code=None, downstream=None):
    """Only a refusal is retained. No new journal, reservation or clearing API."""
    name = "assurance_hold_" + execution.execution_id + ".json"
    binding = {"schema_version": SCHEMA, "kind": "manual-hold",
               "immediate_archive_hash": immediate.record_hash, "execution_id": execution.execution_id,
               "plan_hash": execution.plan_hash, "intent_hash": execution.intent_hash}
    with archive._storage._locked() as fd:
        packet, current = archive._read_record(fd, "archive_" + execution.execution_id + ".json")
        if current != immediate:
            raise ValueError()
        with journal._locked() as journal_fd:
            records = packet["journal_records"]
            if journal._records(journal_fd, execution) != (
                records["intent"], records["dispatch"], records["receipt"],
            ):
                raise ValueError()
            prior = archive._storage._read(fd, name, optional=True)
            if prior is not None:
                reason = prior["record"]["blocking_code"]
                bound = prior["record"]["downstream_archive_hash"]
                if (reason not in _HOLDS or not _hash(bound)
                        or prior["record"] != {**binding, "blocking_code": reason, "downstream_archive_hash": bound}
                        or prior != {"record": prior["record"], "record_hash": _digest(prior["record"])}):
                    raise ValueError()
                return PilotAssuranceAssessment(reason, hold_retained=True)
            if downstream is None:
                return None
            # Recheck the exact pair and attempt marker under both locks. A
            # replacement between comparison and persistence must never bind.
            pair = archive._storage._read(fd, _pair_name(execution))
            marker = archive._storage._read(fd, "downstream_attempt_" + execution.execution_id + ".json")
            if (set(pair) != {"record", "record_hash"} or pair["record_hash"] != downstream.record_hash
                    or _digest(pair["record"]) != downstream.record_hash
                    or _digest(marker) != downstream.attempt_marker_hash):
                raise ValueError()
            if code in _HOLDS:
                record = {**binding, "blocking_code": code, "downstream_archive_hash": downstream.record_hash}
                archive._storage._write_new(fd, name, {"record": record, "record_hash": _digest(record)})
                return PilotAssuranceAssessment(code, hold_retained=True)
    return None


def _compare(packet, pair, observation, commit_hash):
    plan, saved = packet["approved_plan"], packet["journal_records"]
    intent, states = saved["intent"], packet["normalized_snapshots"]
    scope = packet["collection_records"]["before"]["scope"]
    scope_hash = _digest(scope)
    day = scope["stay_date"]
    applied, = intent["request"]["body"]["overrides"]
    original_hash = packet["snapshot_hashes"]["override_before"]
    pins = plan.get("pilot_assurance_scope")
    if (plan.get("pilot_rollback_scope") != {
            "policy": "restore-existing-minmax-only", "before_override_hash": original_hash}
        or type(pins) is not dict or set(pins) != {"draft_hash", "guest_terms_hash"}):
        return "draft-ownership-unproven"
    original = _before_bounds(
        states["override_before"], scope=scope, currency=scope["currency"],
        dispatch=_time(saved["dispatch"]["recorded_at"]), pricelabs_before=states["pricelabs_before"])
    draft = observation.get("draft")
    if (type(draft) is not dict or _digest(draft) != pins["draft_hash"]
        or any(not _hash(draft.get(k)) for k in ("owner_hash", "base_revision_hash", "draft_id_hash"))
        or set(draft) != {"owner_hash", "base_revision_hash", "draft_id_hash", "scope_hash",
                          "request_hash", "before_override_hash", "unpublished", "atomic_commit_or_discard"}
        or draft["before_override_hash"] != original_hash or draft["scope_hash"] != scope_hash
        or draft["request_hash"] != intent["scope"]["request_hash"]
        or draft["unpublished"] is not True or draft["atomic_commit_or_discard"] is not True):
        return "draft-ownership-unproven"
    # The independently retained commit digest pins the revision assigned at
    # publication. A later observation cannot nominate its own expected version.
    commit = observation.get("commit")
    if (type(commit) is not dict or _digest(commit) != commit_hash
        or set(commit) != {"intent_hash", "draft_hash", "owner_hash", "revision_hash"}
        or commit["intent_hash"] != packet["intent_hash"] or commit["draft_hash"] != pins["draft_hash"]
        or commit["owner_hash"] != draft["owner_hash"] or not _hash(commit["revision_hash"])
        or commit["revision_hash"] == draft["base_revision_hash"]):
        return "commit-unbound"

    current = observation["current"]
    if (set(current) != {"scope_hash", "owner_hash", "revision_hash", "min_price", "max_price", "observed_at"}
        or current["scope_hash"] != scope_hash):
        return "invalid-observation"
    if any(current[key] != commit[key] for key in ("owner_hash", "revision_hash")):
        return "owner-revision-conflict"
    keys = ("min_price", "max_price")
    bounds = tuple(_money(current[key]) for key in keys)
    expected = tuple(_money(applied[key]) for key in keys)
    if bounds != expected:
        if bounds != original and all(b in (old, new) for b, old, new in zip(bounds, original, expected)):
            return "partial-reversal"
        return "bounds-changed"

    guest = observation["guest"]
    if set(guest) != {"terms", "bookable", "nightly_price", "observed_at"}:
        return "invalid-observation"
    row, = pair["packets"]["nowistay"]["nowistay_state"]["items"]
    terms = guest["terms"]
    if (type(terms) is not dict or _digest(terms) != pins["guest_terms_hash"]
        or set(terms) != {"scope_hash", "channel", "guests", "nights", "price_basis",
                          "min_stay", "restrictions_hash"}
        or terms["scope_hash"] != scope_hash or row["stay_date"] != day
        or terms["channel"] != "airbnb" or terms["price_basis"] != "nightly"
        or any(type(terms[k]) is not int or terms[k] < 1 for k in ("guests", "nights", "min_stay"))
        or terms["min_stay"] != row["min_stay"] or terms["nights"] < terms["min_stay"]
        or not _hash(terms["restrictions_hash"])):
        return "guest-terms-mismatch"
    if guest["bookable"] is not True or _money(guest["nightly_price"]) != _money(row["price"]):
        return "guest-quote-mismatch"
    now = datetime.now(timezone.utc)
    if (date.fromisoformat(day) < now.date()
        or not (now - MAX_AFTER_AGE <= _time(pair["recorded_at"]) <= _time(current["observed_at"])
                <= _time(guest["observed_at"]) <= now)):
        return "observation-time-invalid"
    return None


def assess_pilot_assurance(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal, execution: PilotExecutionHandle,
    observation: dict | None = None, commit_hash: str | None = None,
) -> PilotAssuranceAssessment:
    """Check external attestations or rediscover a previous refusal after restart.

    A refusal against a bound observation is permanent for this execution.
    Even internally consistent observations carry no proof of authentication,
    reversibility, guest enforcement or authority to take any action.
    """
    unresolved = PilotAssuranceAssessment("local-evidence-unresolved")
    try:
        after = assess_pilot_after_restart(archive=archive, journal=journal, handle=execution)
        immediate = after.evidence_handle
        if (immediate is None or not after.attempt_recorded
            or after.journal_phase != "accepted-unverified"):
            return unresolved
        prior = _hold(archive, journal, execution, immediate)
        if prior is not None:
            return prior
        if observation is None:
            return PilotAssuranceAssessment("observation-missing")
        packet = archive.inspect(journal=journal, handle=immediate)
        # A negative observation may first arrive after the original provider
        # reads expire. A sealed historical match can only support a refusal.
        downstream, pair, price, later = _read_bound_downstream(
            archive=archive, journal=journal, execution=execution)
        historical = PilotDownstreamAssessment(
            execution_id=execution.execution_id, status="matched-candidate-manual-review",
            verification_status="after-state-matched", blocking_codes=(),
            immediate_archive_hash=immediate.record_hash, pricelabs_record_hash=price.record_hash,
            nowistay_record_hash=later.record_hash)
        if (downstream.immediate_archive_hash != immediate.record_hash
            or _digest(pair["assessment"]) != _digest(asdict(historical))):
            return unresolved
        supplied = _freeze(observation)
        if (type(supplied) is not dict or supplied.get("schema_version") != SCHEMA
            or supplied.get("downstream_archive_hash") != downstream.record_hash
            or set(supplied) - {"schema_version", "downstream_archive_hash", "draft", "commit", "current", "guest"}):
            return PilotAssuranceAssessment("observation-unbound")
        try:
            code = _compare(packet, pair, supplied, commit_hash)
        except (ValueError, KeyError, IndexError, TypeError, ArithmeticError):
            code = "invalid-observation"
        if code is None:
            checked = inspect_sealed_pilot_downstream(archive=archive, journal=journal, execution=execution)
            if (checked.evidence_handle != downstream or checked.blocking_codes
                or checked.assessment_status != "matched-candidate-manual-review"):
                return unresolved
        return (_hold(archive, journal, execution, immediate, code, downstream)
                or PilotAssuranceAssessment("independent-verification-required"))
    except Exception:
        # Never echo private evidence, paths or exception details to an operator.
        return unresolved
