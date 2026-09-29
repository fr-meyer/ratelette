"""One bounded, source-only downstream read attempt for a sealed pilot.

The caller authenticates the owner and schedule. This module has no runtime
entrypoint, write transport, retry, or completion authority.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_collection import GcpPilotEvidenceCollector
from ratelette.pilot_downstream_archive import (
    PilotDownstreamArchiveState, seal_supplied_pilot_downstream,
)
from ratelette.pilot_downstream_restart import assess_pilot_downstream_restart
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal

_MAX_WINDOW = timedelta(minutes=10)


class PilotDownstreamCollectionError(ValueError):
    """Safe category only; never include provider data or private paths."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _scope(archive, journal, execution):
    saved, immediate, completed = archive._downstream_source(journal, execution)
    packet = archive.inspect(journal=journal, handle=immediate)
    if packet["journal_records"] != saved:
        raise ValueError()
    intent = saved["intent"]
    dates = intent["scope"]["exact_dates"]
    overrides = intent["request"]["body"]["overrides"]
    if len(dates) != 1 or len(overrides) != 1:
        raise ValueError()
    return (
        (intent["scope"]["listing_id"], intent["scope"]["pms"],
         packet["approved_plan"]["pilot_verification_scope"]["property_id"],
         overrides[0]["currency"]),
        dates[0], completed,
    )


def collect_and_archive_pilot_downstream(
    *, archive: PilotEvidenceArchive, journal: PilotExecutionJournal,
    execution: PilotExecutionHandle, collector: GcpPilotEvidenceCollector,
    window_start: datetime, window_end: datetime,
) -> PilotDownstreamArchiveState:
    """Consume one marker, make two sequential read-only collections, seal pair.

    The trusted caller must authenticate the exact collection schedule and
    owner-channel approval before invoking this function. A failure after
    reservation leaves the marker consumed; inspect restart state manually.
    """
    if (type(archive) is not PilotEvidenceArchive
        or type(journal) is not PilotExecutionJournal
        or type(execution) is not PilotExecutionHandle
        or type(collector) is not GcpPilotEvidenceCollector
        or type(window_start) is not datetime
        or type(window_end) is not datetime
        or window_start.tzinfo is None or window_end.tzinfo is None
        or window_start.utcoffset() is None
        or window_end.utcoffset() is None):
        raise PilotDownstreamCollectionError("downstream-collection-input-invalid")
    start = window_start.astimezone(timezone.utc)
    end = window_end.astimezone(timezone.utc)
    if not timedelta(0) < end - start <= _MAX_WINDOW:
        raise PilotDownstreamCollectionError("downstream-collection-input-invalid")
    try:
        expected, stay_date, completed = _scope(archive, journal, execution)
        if (not all(type(value) is str and value for value in (*expected, stay_date))
            or (collector.listing_id, collector.pms, collector.property_id,
                collector.currency) != expected
            or not completed < start):
            raise ValueError()
        restart = assess_pilot_downstream_restart(
            archive=archive, journal=journal, execution=execution)
    except Exception:
        raise PilotDownstreamCollectionError("downstream-collection-source-blocked") from None
    if restart.status != "no-local-downstream-attempt":
        raise PilotDownstreamCollectionError("downstream-collection-consumed")
    if not start <= _now() < end:
        raise PilotDownstreamCollectionError("downstream-collection-window-closed")

    try:
        archive.reserve_downstream_collection_attempt(
            journal=journal, execution=execution)
    except Exception:
        raise PilotDownstreamCollectionError("downstream-collection-consumed") from None

    def read_once():
        if (not start <= _now() < end
            or (collector.listing_id, collector.pms, collector.property_id,
                collector.currency) != expected):
            raise PilotDownstreamCollectionError("downstream-collection-window-closed")
        try:
            packet = collector.collect(stay_date=stay_date, phase="after")
        except Exception:
            raise PilotDownstreamCollectionError("downstream-collection-unavailable") from None
        if not start <= _now() < end:
            raise PilotDownstreamCollectionError("downstream-collection-window-closed")
        return packet

    first = read_once()
    second = read_once()
    try:
        return seal_supplied_pilot_downstream(
            archive=archive, journal=journal, execution=execution,
            pricelabs_followup=first, nowistay_followup=second)
    except Exception:
        raise PilotDownstreamCollectionError("downstream-collection-archive-blocked") from None
