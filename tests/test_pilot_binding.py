"""Cross-component synthetic proof for collector, journal and archive."""
import copy
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import test_pilot_collection as collection_fixtures
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_archive import PilotArchiveError, PilotEvidenceArchive
from ratelette.pilot_binding import PilotBindingError, _collection_record, archive_collected_pilot_pair
from ratelette.pilot_collection import CollectedPilotEvidence, LEGACY_SCHEMA, _canonical
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
    PriceLabsLiveWriteGate,
)


class PilotBindingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = collection_fixtures.PilotCollectionTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-pilot-binding-")
        self.addCleanup(self.tmp.cleanup)
        self.before = self.fixture.collect("before")
        self.batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo", pms="channex",
            overrides=[PriceLabsClearFinalPriceKeepMinMaxOverride(
                date="2026-11-21", currency="EUR", min_price="130",
                max_price="305", reason="approved synthetic pilot")],
        )
        request = {"method": "POST", "path": self.batch.path(), "body": self.batch.as_body()}
        request_hash = hashlib.sha256(_canonical(request)).hexdigest()
        self.plan = {
            "id": "synthetic-plan", "mode": "review-only", "writes_enabled": False,
            "approval_status": "reviewable", "approval_blockers": [],
            "changes": [{"listing_id": "demo", "stay_date": "2026-11-21",
                         "currency": "EUR", "local_min": "130", "local_max": "305"}],
            "pilot_scope": {
                "provider": "pricelabs", "listing_id": "demo", "pms": "channex",
                "exact_dates": ["2026-11-21"], "max_dates": 1,
                "request_hash": request_hash, "after_snapshot_path": "private/after.json",
            },
            "pilot_verification_scope": {"property_id": "987654", "price_basis": "nightly"},
        }
        self.entry = approval_entry_from_plan(
            self.plan, approver="Synthetic", decision="approved",
            decided_at="2026-09-28T00:00:00Z", evidence_refs=["synthetic/before"],
        )
        self.gate = PriceLabsLiveWriteGate(
            live_write_approved=True, approved_by="Synthetic",
            approval_reference="approval-ledger:" + plan_hash(self.plan),
            approved_at=self.entry.decided_at, plan_id=self.plan["id"],
            plan_hash=plan_hash(self.plan), execution_id="synthetic-binding",
            after_snapshot_path="private/after.json", exact_dates=self.batch.dates(),
        )
        self.journal = PilotExecutionJournal(Path(self.tmp.name) / "journal")
        self.handle = self.journal.reserve(
            batch=self.batch, gate=self.gate, approved_plan=self.plan, approval_entry=self.entry,
        )
        self.archive = PilotEvidenceArchive(Path(self.tmp.name) / "archive")

    def seal(self, outcome="accepted"):
        if outcome != "not-sent":
            self.journal.start_dispatch(self.handle)
        self.journal.record_receipt(
            self.handle, outcome=outcome, http_status=200 if outcome == "accepted" else None,
        )
        self.after = self.fixture.collect("after")

    def bind(self, **changes):
        return archive_collected_pilot_pair(
            archive=self.archive, journal=self.journal, handle=self.handle,
            approved_plan=self.plan, before=self.before, after=self.after, **changes,
        )

    def packet(self, original, edit):
        payload = copy.deepcopy(original.as_dict())
        edit(payload)
        return CollectedPilotEvidence(_canonical(payload))

    def test_synthetic_collector_pair_is_privately_archived_without_authority(self):
        self.seal()
        evidence = self.bind()
        reopened = PilotEvidenceArchive(Path(self.tmp.name) / "archive")
        stored = reopened.inspect(journal=self.journal, handle=evidence)
        self.assertEqual(stored["execution_id"], self.handle.execution_id)
        self.assertEqual(len(stored["snapshot_hashes"]), 10)
        self.assertEqual(stored["collection_records"]["before"]["record_hash"],
                         self.before.record_hash)
        self.assertEqual(stored["collection_records"]["after"]["record_hash"],
                         self.after.record_hash)
        self.assertEqual(stored["collection_records"]["before"]["provenance"],
                         self.before.as_dict()["provenance"])
        for phase in ("before", "after"):
            for flag in (
                "writes_enabled", "provider_writes_enabled",
                "source_authentication_proven", "automatic_retry_allowed",
                "rollback_authorized", "live_pilot_complete", "automation_ready",
            ):
                self.assertIs(stored["collection_records"][phase][flag], False)
        self.assertNotIn("source_snapshots", stored)
        self.assertEqual(
            stored["snapshot_hashes"]["source:nowistay-before"],
            self.before.as_dict()["snapshot_hashes"]["nowistay"],
        )
        self.assertEqual(
            stored["snapshot_hashes"]["source:pricelabs-after"],
            self.after.as_dict()["snapshot_hashes"]["pricelabs"],
        )
        self.assertEqual(stored["verification"]["blocking_codes"], ["before-price-basis-mismatch"])
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete", "automation_ready"):
            self.assertIs(stored[flag], False)
        self.assertEqual((Path(self.tmp.name) / "archive").stat().st_mode & 0o777, 0o700)

    def test_archive_normalizes_legacy_metadata_authority_for_v2_round_trip(self):
        # The fixture uses the legacy schema with synthetic property IDs
        # and regenerated snapshot and record hashes.
        fixture_path = Path(__file__).with_name("fixtures") / "pilot-collection-v1.fixture"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        self.assertEqual(
            fixture["fixture_format"],
            "synthetic-pilot-collection-v1",
        )
        packets = {phase: fixture[phase]["packet"] for phase in ("before", "after")}
        for phase, packet in packets.items():
            self.assertEqual(packet["schema_version"], LEGACY_SCHEMA)
            self.assertEqual(
                hashlib.sha256(_canonical(packet)).hexdigest(),
                fixture[phase]["record_hash"],
            )
            self.assertEqual(packet["nowistay_state"]["source"], "nowistay-readonly")
            self.assertIn("property_id", packet["source_snapshots"]["nowistay"])
            self.assertNotIn("propertyId", packet["source_snapshots"]["nowistay"])

        legacy_gate = replace(self.gate, execution_id="synthetic-legacy-binding")
        legacy_journal = PilotExecutionJournal(Path(self.tmp.name) / "legacy-journal")
        with patch(
            "ratelette.pilot_journal._now",
            side_effect=(
                "2026-09-28T00:00:20+00:00",
                "2026-09-28T00:00:30+00:00",
                "2026-09-28T00:00:40+00:00",
            ),
        ):
            legacy_handle = legacy_journal.reserve(
                batch=self.batch,
                gate=legacy_gate,
                approved_plan=self.plan,
                approval_entry=self.entry,
            )
            legacy_journal.start_dispatch(legacy_handle)
            legacy_journal.record_receipt(
                legacy_handle,
                outcome="accepted",
                http_status=200,
            )
        legacy_archive = PilotEvidenceArchive(Path(self.tmp.name) / "legacy-archive")
        metadata = {
            phase: _collection_record(packets[phase], fixture[phase]["record_hash"])
            for phase in ("before", "after")
        }
        # Historical callers retained the packet hash but omitted authority
        # fields from the metadata projection. The complete immutable v1 packet
        # still binds those values as false and is validated before normalization.
        for record in metadata.values():
            for flag in (
                "writes_enabled", "provider_writes_enabled",
                "source_authentication_proven", "live_pilot_complete",
                "automatic_retry_allowed", "rollback_authorized",
                "automation_ready",
            ):
                record.pop(flag)
        before_data, after_data = packets["before"], packets["after"]
        with patch(
            "ratelette.pilot_verification._verification_now",
            return_value=datetime.fromisoformat("2026-09-28T00:01:10+00:00"),
        ):
            evidence = legacy_archive.store_after(
                journal=legacy_journal,
                handle=legacy_handle,
                approved_plan=self.plan,
                pricelabs_before=before_data["pricelabs_state"],
                nowistay_before=before_data["nowistay_state"],
                override_before=before_data["override_state"],
                pricelabs_after=after_data["pricelabs_state"],
                nowistay_after=after_data["nowistay_state"],
                override_after=after_data["override_state"],
                source_snapshots={
                    "pricelabs-before": before_data["source_snapshots"]["pricelabs"],
                    "nowistay-before": before_data["source_snapshots"]["nowistay"],
                    "pricelabs-after": after_data["source_snapshots"]["pricelabs"],
                    "nowistay-after": after_data["source_snapshots"]["nowistay"],
                },
                nowistay_sources={
                    "before": "nowistay-readonly",
                    "after": "nowistay-readonly",
                },
                collection_records=metadata,
            )
        stored = legacy_archive.inspect(journal=legacy_journal, handle=evidence)
        self.assertEqual(stored["collection_records"]["before"]["schema_version"], LEGACY_SCHEMA)
        self.assertEqual(stored["collection_records"]["after"]["schema_version"], LEGACY_SCHEMA)
        self.assertEqual(
            stored["collection_records"]["before"]["record_hash"],
            fixture["before"]["record_hash"],
        )
        for phase in ("before", "after"):
            for flag in (
                "writes_enabled", "provider_writes_enabled",
                "source_authentication_proven", "live_pilot_complete",
                "automatic_retry_allowed", "rollback_authorized",
                "automation_ready",
            ):
                self.assertIs(stored["collection_records"][phase][flag], False)
        self.assertEqual(
            stored["verification"]["blocking_codes"],
            ["before-price-basis-mismatch"],
        )

        binding_gate = replace(
            self.gate,
            execution_id="synthetic-legacy-binding-adapter",
        )
        binding_journal = PilotExecutionJournal(
            Path(self.tmp.name) / "legacy-binding-journal"
        )
        with patch(
            "ratelette.pilot_journal._now",
            side_effect=(
                "2026-09-28T00:00:20+00:00",
                "2026-09-28T00:00:30+00:00",
                "2026-09-28T00:00:40+00:00",
            ),
        ):
            binding_handle = binding_journal.reserve(
                batch=self.batch,
                gate=binding_gate,
                approved_plan=self.plan,
                approval_entry=self.entry,
            )
            binding_journal.start_dispatch(binding_handle)
            binding_journal.record_receipt(
                binding_handle,
                outcome="accepted",
                http_status=200,
            )
        binding_archive = PilotEvidenceArchive(
            Path(self.tmp.name) / "legacy-binding-archive"
        )
        with patch(
            "ratelette.pilot_verification._verification_now",
            return_value=datetime.fromisoformat("2026-09-28T00:01:10+00:00"),
        ):
            binding_evidence = archive_collected_pilot_pair(
                archive=binding_archive,
                journal=binding_journal,
                handle=binding_handle,
                approved_plan=self.plan,
                before=CollectedPilotEvidence(_canonical(packets["before"])),
                after=CollectedPilotEvidence(_canonical(packets["after"])),
            )
        binding_record = binding_archive.inspect(
            journal=binding_journal,
            handle=binding_evidence,
        )
        self.assertEqual(binding_record["nowistay_sources"], {
            "before": "nowistay-readonly", "after": "nowistay-readonly",
        })
        self.assertEqual(
            binding_record["collection_records"]["before"]["schema_version"],
            LEGACY_SCHEMA,
        )
        self.assertEqual(
            binding_record["collection_records"]["after"]["schema_version"],
            LEGACY_SCHEMA,
        )

    def test_archive_and_recovery_use_explicit_legacy_sources_without_collection_metadata(self):
        fixture_path = Path(__file__).with_name("fixtures") / "pilot-collection-v1.fixture"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        before_data = fixture["before"]["packet"]
        after_data = fixture["after"]["packet"]
        legacy_gate = replace(self.gate, execution_id="synthetic-legacy-no-metadata")
        legacy_journal = PilotExecutionJournal(Path(self.tmp.name) / "legacy-no-metadata-journal")
        with patch(
            "ratelette.pilot_journal._now",
            side_effect=(
                "2026-09-28T00:00:20+00:00",
                "2026-09-28T00:00:30+00:00",
                "2026-09-28T00:00:40+00:00",
            ),
        ):
            legacy_handle = legacy_journal.reserve(
                batch=self.batch,
                gate=legacy_gate,
                approved_plan=self.plan,
                approval_entry=self.entry,
            )
            legacy_journal.start_dispatch(legacy_handle)
            legacy_journal.record_receipt(
                legacy_handle,
                outcome="accepted",
                http_status=200,
            )
        legacy_archive = PilotEvidenceArchive(Path(self.tmp.name) / "legacy-no-metadata-archive")
        with patch(
            "ratelette.pilot_verification._verification_now",
            return_value=datetime.fromisoformat("2026-09-28T00:01:10+00:00"),
        ):
            evidence = legacy_archive.store_after(
                journal=legacy_journal,
                handle=legacy_handle,
                approved_plan=self.plan,
                pricelabs_before=before_data["pricelabs_state"],
                nowistay_before=before_data["nowistay_state"],
                override_before=before_data["override_state"],
                pricelabs_after=after_data["pricelabs_state"],
                nowistay_after=after_data["nowistay_state"],
                override_after=after_data["override_state"],
                source_snapshots={
                    "pricelabs-before": before_data["source_snapshots"]["pricelabs"],
                    "nowistay-before": before_data["source_snapshots"]["nowistay"],
                    "pricelabs-after": after_data["source_snapshots"]["pricelabs"],
                    "nowistay-after": after_data["source_snapshots"]["nowistay"],
                },
                nowistay_sources={
                    "before": "nowistay-readonly",
                    "after": "nowistay-readonly",
                },
            )

        stored = legacy_archive.inspect(journal=legacy_journal, handle=evidence)
        self.assertIsNone(stored["collection_records"])
        self.assertEqual(
            stored["verification"]["blocking_codes"],
            ["before-price-basis-mismatch"],
        )

    def test_binding_derives_nowistay_source_for_each_collection_schema(self):
        self.seal()
        fixture_path = Path(__file__).with_name("fixtures") / "pilot-collection-v1.fixture"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        evidence = archive_collected_pilot_pair(
            archive=self.archive,
            journal=self.journal,
            handle=self.handle,
            approved_plan=self.plan,
            before=CollectedPilotEvidence(_canonical(fixture["before"]["packet"])),
            after=self.after,
        )
        stored = self.archive.inspect(journal=self.journal, handle=evidence)
        self.assertEqual(stored["nowistay_sources"], {
            "before": "nowistay-readonly", "after": "nowistay-public-rest",
        })
        self.assertEqual(
            stored["collection_records"]["before"]["schema_version"],
            LEGACY_SCHEMA,
        )
        self.assertEqual(
            stored["collection_records"]["after"]["schema_version"],
            self.after.as_dict()["schema_version"],
        )

    def test_archive_refuses_collection_provenance_not_bound_to_saved_bodies(self):
        self.seal()
        before, after = self.before.as_dict(), self.after.as_dict()
        metadata = {
            "before": _collection_record(before, self.before.record_hash),
            "after": _collection_record(after, self.after.record_hash),
        }
        metadata["before"]["record_hash"] = "0" * 64
        with self.assertRaisesRegex(PilotArchiveError, "^collection-binding-invalid$"):
            self.archive.store_after(
                journal=self.journal, handle=self.handle, approved_plan=self.plan,
                pricelabs_before=before["pricelabs_state"],
                nowistay_before=before["nowistay_state"],
                override_before=before["override_state"],
                pricelabs_after=after["pricelabs_state"],
                nowistay_after=after["nowistay_state"],
                override_after=after["override_state"],
                source_snapshots={
                    "pricelabs-before": before["source_snapshots"]["pricelabs"],
                    "nowistay-before": before["source_snapshots"]["nowistay"],
                    "pricelabs-after": after["source_snapshots"]["pricelabs"],
                    "nowistay-after": after["source_snapshots"]["nowistay"],
                },
                nowistay_sources={
                    "before": "nowistay-public-rest",
                    "after": "nowistay-public-rest",
                },
                collection_records=metadata,
            )
        self.assertEqual(list((Path(self.tmp.name) / "archive").glob("archive_*.json")), [])

    def test_redacted_archive_revalidates_authority_and_provider_receipts(self):
        self.seal()
        evidence = self.bind()
        path = Path(self.tmp.name) / "archive" / (
            "archive_" + evidence.execution_id + ".json"
        )
        original = json.loads(path.read_text(encoding="utf-8"))

        def rewrite(edit):
            envelope = copy.deepcopy(original)
            edit(envelope["record"]["collection_records"]["before"])
            envelope["record_hash"] = hashlib.sha256(
                _canonical(envelope["record"])
            ).hexdigest()
            path.write_text(json.dumps(envelope), encoding="utf-8")
            return replace(evidence, record_hash=envelope["record_hash"])

        edits = (
            ("authority", lambda record: record.update(automation_ready=True)),
            ("missing-authority", lambda record: record.pop("rollback_authorized")),
            ("pricelabs-route", lambda record: record["provenance"]["pricelabs"][0].update(
                endpoint="https://untrusted.example/listings/demo"
            )),
            ("pricelabs-status", lambda record: record["provenance"]["pricelabs"][1].update(
                http_status=202
            )),
            ("nowistay-route", lambda record: record["provenance"]["nowistay"][-1].update(
                route="/public/v1/properties/42/calendar"
            )),
            ("receipt-clock", lambda record: record["provenance"]["pricelabs"][0].update(
                started_at="2026-09-27T23:59:59+00:00"
            )),
        )
        for name, edit in edits:
            with self.subTest(name=name), self.assertRaisesRegex(
                PilotArchiveError, "^archive-integrity-invalid$"
            ):
                self.archive.inspect(journal=self.journal, handle=rewrite(edit))
        path.write_text(json.dumps(original), encoding="utf-8")
        self.assertEqual(
            self.archive.inspect(journal=self.journal, handle=evidence)["execution_id"],
            evidence.execution_id,
        )

    def test_self_consistent_wrong_nowistay_route_cannot_be_archived(self):
        self.seal()
        forged = self.packet(
            self.before,
            lambda packet: packet["provenance"]["nowistay"][-1].update(
                route="/public/v1/properties/42/calendar"),
        )
        with self.assertRaisesRegex(PilotArchiveError, "^collection-binding-invalid$"):
            archive_collected_pilot_pair(
                archive=self.archive, journal=self.journal, handle=self.handle,
                approved_plan=self.plan, before=forged, after=self.after,
            )
        self.assertEqual(list((Path(self.tmp.name) / "archive").glob("archive_*.json")), [])

    def test_self_consistent_wrong_pricelabs_route_cannot_be_archived(self):
        self.seal()
        edits = (
            ("endpoint", 0, {"endpoint": "https://untrusted.example/listings/demo"}),
            ("method", 0, {"method": "POST"}),
            ("query", 2, {"query": {"pms": "other"}}),
            ("body", 1, {"body": {"listings": [{"pms": "other", "id": "demo"}]}}),
            ("extra-field", 0, {"untrusted": True}),
        )
        for name, index, change in edits:
            with self.subTest(name=name):
                forged = self.packet(
                    self.before,
                    lambda packet: packet["provenance"]["pricelabs"][index].update(change),
                )
                with self.assertRaisesRegex(
                    PilotArchiveError, "^collection-binding-invalid$"
                ):
                    archive_collected_pilot_pair(
                        archive=self.archive, journal=self.journal, handle=self.handle,
                        approved_plan=self.plan, before=forged, after=self.after,
                    )
                self.assertEqual(
                    list((Path(self.tmp.name) / "archive").glob("archive_*.json")), []
                )

    def test_not_sent_receipt_archives_blocked_evidence_without_retry(self):
        self.seal("not-sent")
        evidence = self.bind()
        stored = self.archive.inspect(journal=self.journal, handle=evidence)
        self.assertEqual(stored["journal_records"]["phase"], "not-sent")
        self.assertEqual(stored["verification"]["blocking_codes"], ["transport-unresolved"])
        self.assertIsNone(stored["recovery"]["review_candidate"])
        self.assertIs(stored["automatic_retry_allowed"], False)

    def test_wrong_scope_phase_hash_and_flags_create_no_packet(self):
        self.seal()
        cases = [
            self.packet(self.before, lambda p: p["scope"].update(property_id="42")),
            self.packet(self.before, lambda p: p.update(phase="after")),
            self.packet(self.before, lambda p: p["snapshot_hashes"].update(nowistay="0" * 64)),
            self.packet(self.before, lambda p: p.update(source_authentication_proven=True)),
            CollectedPilotEvidence(self.before._data + b" "),
        ]
        for wrong in cases:
            with self.subTest(case=cases.index(wrong)), self.assertRaisesRegex(
                PilotBindingError, "^collection-packet-invalid$"
            ):
                archive_collected_pilot_pair(
                    archive=self.archive, journal=self.journal, handle=self.handle,
                    approved_plan=self.plan, before=wrong, after=self.after,
                )
            self.assertEqual(list((Path(self.tmp.name) / "archive").glob("archive_*.json")), [])

    def test_unsealed_journal_and_changed_plan_reject_before_archive(self):
        self.after = self.fixture.collect("after")
        with self.assertRaisesRegex(PilotBindingError, "^journal-unresolved$"):
            self.bind()
        self.seal()
        changed = copy.deepcopy(self.plan)
        changed["id"] = "other"
        with self.assertRaisesRegex(PilotBindingError, "^collection-binding-invalid$"):
            archive_collected_pilot_pair(
                archive=self.archive, journal=self.journal, handle=self.handle,
                approved_plan=changed, before=self.before, after=self.after,
            )
        self.assertEqual(list((Path(self.tmp.name) / "archive").glob("archive_*.json")), [])
