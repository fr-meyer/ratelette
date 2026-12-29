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
from ratelette.pilot_verification import MAX_AFTER_AGE, _money, _override, _time

SCHEMA = "ratelette.pilot_assurance/v1"
DRIFT_SCHEMA = "ratelette.pilot_assurance/v2"
_HOLDS = {
    "draft-ownership-unproven", "commit-unbound", "owner-revision-conflict",
    "partial-reversal", "bounds-changed", "guest-terms-mismatch",
    "guest-quote-mismatch", "observation-time-invalid", "invalid-observation",
    "preapproval-override-invalid", "fresh-identity-unbound",
    "predispatch-owner-revision-conflict", "predispatch-bounds-changed",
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


def _check_preapproval(packet, prior, fresh_bounds, draft, identity, identity_hash):
    """Compare two independently bound observations without rewriting either."""
    states = packet["normalized_snapshots"]
    fresh = states["override_before"]
    before = packet["collection_records"]["before"]
    scope = before["scope"]
    records = packet["journal_records"]
    approved = _time(records["intent"]["approved_at"])
    dispatch = _time(records["dispatch"]["recorded_at"])
    started = _time(before["collection_started_at"])
    if not (dispatch - MAX_AFTER_AGE <= _time(prior["observed_at"]) <= approved
            <= started <= _time(fresh["observed_at"]) <= dispatch):
        return "preapproval-override-invalid"
    allowed = {
        "schema_version", "listing_id", "pms", "property_id", "currency", "source",
        "mode", "writes_enabled", "provider_writes_enabled", "isError", "errors",
        "observed_at", "evidence_ref", "overrides", "listing_price_row",
    }
    for envelope, earliest in ((prior, dispatch - MAX_AFTER_AGE), (fresh, started)):
        rows = envelope.get("overrides")
        listing = envelope.get("listing_price_row")
        if (set(envelope) - allowed or type(rows) is not list or len(rows) != 1
            or type(rows[0]) is not dict or type(listing) is not dict):
            return "preapproval-override-invalid"
        row = rows[0]
        if (set(row) - {"date", "min_price", "max_price", "min_price_type", "max_price_type",
                           "currency", "observed_at", "price", "price_type"}
            or isinstance(row.get("price"), bool) or row.get("price") not in (None, 0, "0")
            or set(listing) - {"date", "currency", "price", "observed_at"}):
            return "preapproval-override-invalid"
        if any("observed_at" in item and _time(item["observed_at"]) < earliest
               for item in (row, listing)):
            return "preapproval-override-invalid"
    # The preapproval listing must agree with the independently normalized
    # fresh price. Neither timestamp is substituted to make that check pass.
    row, = prior["overrides"]
    bounds = _money(row["min_price"]), _money(row["max_price"])
    if bounds[0] > bounds[1]:
        return "preapproval-override-invalid"
    _override(prior, scope=scope, currency=scope["currency"], minimum=bounds[0], maximum=bounds[1],
              pricelabs_row=states["pricelabs_before"]["items"][0],
              receipt=dispatch - MAX_AFTER_AGE, now=approved)
    binding = {
        "execution_id": packet["execution_id"], "draft_hash": _digest(draft),
        "override_hash": packet["snapshot_hashes"]["override_before"], "observed_at": fresh["observed_at"],
    }
    if (type(identity) is not dict or not _hash(identity_hash) or _digest(identity) != identity_hash
        or set(identity) != set(binding) | {"owner_hash", "revision_hash"}
        or not _hash(identity.get("owner_hash")) or not _hash(identity.get("revision_hash"))
        or any(identity[key] != value for key, value in binding.items())):
        return "fresh-identity-unbound"
    if identity["owner_hash"] != draft["owner_hash"] or identity["revision_hash"] != draft["base_revision_hash"]:
        return "predispatch-owner-revision-conflict"
    if bounds != fresh_bounds:
        return "predispatch-bounds-changed"
    return None


def _compare(packet, pair, observation, commit_hash, preapproval_override=None, fresh_identity_hash=None):
    plan, saved = packet["approved_plan"], packet["journal_records"]
    intent, states = saved["intent"], packet["normalized_snapshots"]
    scope = packet["collection_records"]["before"]["scope"]
    scope_hash = _digest(scope)
    day = scope["stay_date"]
    applied, = intent["request"]["body"]["overrides"]
    compare_prior = observation["schema_version"] == DRIFT_SCHEMA
    if compare_prior:
        if type(preapproval_override) is not dict:
            return "preapproval-override-invalid"
        prior = _freeze(preapproval_override)
        original_hash = _digest(prior)
    else:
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
    if compare_prior:
        reason = _check_preapproval(
            packet, prior, original, draft, observation.get("fresh_identity"), fresh_identity_hash)
        if reason:
            return reason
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
    preapproval_override: dict | None = None, fresh_identity_hash: str | None = None,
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
        # Bind the envelope before validating its contents. A malformed field
        # in an otherwise bound observation must still leave a durable refusal.
        if type(observation) is not dict:
            return PilotAssuranceAssessment("observation-unbound")
        supplied = observation.copy()
        schema = supplied.get("schema_version")
        bound = supplied.get("downstream_archive_hash")
        if (type(schema) is not str or schema not in (SCHEMA, DRIFT_SCHEMA)
            or type(bound) is not str or bound != downstream.record_hash):
            return PilotAssuranceAssessment("observation-unbound")
        allowed = {"schema_version", "downstream_archive_hash", "draft", "commit", "current", "guest"}
        if schema == DRIFT_SCHEMA:
            allowed.add("fresh_identity")
        elif preapproval_override is not None or fresh_identity_hash is not None:
            return PilotAssuranceAssessment("observation-unbound")
        try:
            if set(supplied) - allowed:
                code = "invalid-observation"
            else:
                code = _compare(packet, pair, _freeze(supplied), commit_hash, preapproval_override, fresh_identity_hash)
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
