"""Synthetic read-only pilot monitor classifications."""
import copy
import unittest
from pathlib import Path
from unittest.mock import patch

import test_pilot_after as support
from ratelette.pilot_archive import _digest
from ratelette.pilot_monitor import PilotMonitorError, assess_pilot_monitor


class PilotMonitorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    @property
    def execution(self):
        return self.fixture.fixture

    def assess(self):
        return assess_pilot_monitor(
            archive=self.execution.archive, journal=self.execution.journal,
            handle=self.execution.handle)

    def packet(self):
        evidence = self.execution.archive.find_sealed_handle(
            journal=self.execution.journal, execution=self.execution.handle)
        return self.execution.archive.inspect(
            journal=self.execution.journal, handle=evidence)

    def assert_no_authority(self, result):
        self.assertTrue(result.manual_review_required)
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "source_authentication_proven", "automatic_retry_allowed",
                     "rollback_authorized", "live_pilot_complete",
                     "automation_ready"):
            self.assertIs(getattr(result, flag), False)

    def test_unsealed_and_absent_after_evidence_never_authorize_action(self):
        result = self.assess()
        self.assertEqual(result.status, "journal-unsealed")
        self.assert_no_authority(result)
        self.fixture.seal()
        result = self.assess()
        self.assertEqual(result.status, "no-local-after-evidence")
        self.assert_no_authority(result)

    def test_attempt_without_archive_requires_manual_reconciliation(self):
        self.fixture.seal()
        self.execution.archive.reserve_after_collection_attempt(
            journal=self.execution.journal, execution=self.execution.handle)
        result = self.assess()
        self.assertEqual(result.status, "attempt-unresolved")
        self.assert_no_authority(result)

    def test_archived_blocked_evidence_is_read_only_and_manual(self):
        self.fixture.seal()
        self.fixture.capture()
        journal_root = Path(self.execution.journal.root)
        archive_root = Path(self.execution.archive.root)
        before = (sorted(p.name for p in journal_root.iterdir()),
                  sorted(p.name for p in archive_root.iterdir()))
        calls = len(self.fixture.fixture.fixture.opener.calls)
        result = self.assess()
        self.assertEqual(result.status, "evidence-blocked-manual-review")
        self.assertEqual(len(self.fixture.fixture.fixture.opener.calls), calls)
        self.assertEqual(
            (sorted(p.name for p in journal_root.iterdir()),
             sorted(p.name for p in archive_root.iterdir())), before)
        self.assert_no_authority(result)

    def recovery_candidate_packet(self):
        packet = copy.deepcopy(self.packet())
        verification = packet["verification"]
        verification["blocking_codes"] = ["downstream-price-mismatch"]
        recovery = packet["recovery"]
        intent = packet["journal_records"]["intent"]
        scope = {
            "listing_id": intent["scope"]["listing_id"],
            "pms": intent["scope"]["pms"],
            "property_id": packet["approved_plan"]["pilot_verification_scope"]["property_id"],
            "stay_date": intent["scope"]["exact_dates"][0],
        }
        original = packet["normalized_snapshots"]["override_before"]
        original["overrides"][0].update(min_price=120, max_price=300)
        packet["snapshot_hashes"]["override_before"] = _digest(original)
        hashes = packet["snapshot_hashes"]
        recovery.update(
            status="recovery-review-needed", blocking_codes=[],
            verification_status="blocked",
            verification_blocking_codes=["downstream-price-mismatch"],
            recovery_review_required=True, scope=scope, currency="EUR",
            snapshot_hashes={key: hashes[key] for key in (
                "pricelabs_before", "nowistay_before", "pricelabs_after",
                "nowistay_after", "override_before", "override_after")},
            review_candidate={
                "operation": "restore-existing-minmax-only", "scope": scope,
                "currency": "EUR", "min_price": "120", "max_price": "300",
                "update_children": False, "fixed_final_price": None,
                "before_override_hash": hashes["override_before"],
                "current_override_hash": hashes["override_after"],
                "requires_new_exact_owner_approval": True,
                "requires_fresh_provider_readback": True,
            })
        return packet

    def test_recovery_candidate_is_only_manual_review(self):
        self.fixture.seal()
        self.fixture.capture()
        packet = self.recovery_candidate_packet()
        with patch.object(self.execution.archive, "inspect", return_value=packet):
            result = self.assess()
        self.assertEqual(result.status, "recovery-candidate-manual-review")
        self.assert_no_authority(result)

    def test_contradictory_or_extra_recovery_fields_block_candidate(self):
        self.fixture.seal()
        self.fixture.capture()

        def rebind_different_before_bounds(packet):
            before = packet["normalized_snapshots"]["override_before"]
            before["overrides"][0]["min_price"] = 119
            bound_hash = _digest(before)
            packet["snapshot_hashes"]["override_before"] = bound_hash
            packet["recovery"]["snapshot_hashes"]["override_before"] = bound_hash
            packet["recovery"]["review_candidate"]["before_override_hash"] = bound_hash

        edits = (
            lambda p: p["recovery"].update(
                blocking_codes=["approved-rollback-scope-mismatch"]),
            lambda p: p["recovery"].update(verification_status="after-state-matched"),
            lambda p: p["verification"].update(after_state_matched=True),
            lambda p: p["verification"].update(status="after-state-matched"),
            lambda p: p["recovery"].update(automatic_rollback_allowed=True),
            lambda p: p["recovery"].update(unexpected_control="present"),
            lambda p: p["recovery"]["review_candidate"].update(
                automatic_restore=True),
            lambda p: p["recovery"]["review_candidate"].update(
                requires_fresh_provider_readback=False),
            lambda p: p["recovery"].update(
                snapshot_hashes={"override_before": "0" * 64}),
            lambda p: p["recovery"]["review_candidate"].update(min_price="invalid"),
            lambda p: p["recovery"]["review_candidate"].update(min_price="NaN"),
            lambda p: p["recovery"]["review_candidate"].update(min_price="0"),
            lambda p: p["recovery"]["review_candidate"].update(min_price="-1"),
            lambda p: p["recovery"]["review_candidate"].update(min_price="400"),
            lambda p: p["recovery"]["review_candidate"].update(max_price="301"),
            lambda p: p["normalized_snapshots"]["override_before"]["overrides"][0].update(
                min_price=119),
            lambda p: p["snapshot_hashes"].update(override_before="0" * 64),
            rebind_different_before_bounds,
        )
        for index, edit in enumerate(edits):
            with self.subTest(index=index):
                packet = self.recovery_candidate_packet()
                edit(packet)
                with patch.object(self.execution.archive, "inspect", return_value=packet):
                    result = self.assess()
                self.assertEqual(result.status, "evidence-blocked-manual-review")
                self.assert_no_authority(result)

    def matched_packet(self):
        packet = copy.deepcopy(self.packet())
        intent = packet["journal_records"]["intent"]
        scope = {
            "listing_id": intent["scope"]["listing_id"],
            "pms": intent["scope"]["pms"],
            "property_id": packet["approved_plan"]["pilot_verification_scope"]["property_id"],
            "stay_date": intent["scope"]["exact_dates"][0],
        }
        hashes = packet["snapshot_hashes"]
        packet["verification"].update(
            status="after-state-matched", after_state_matched=True,
            blocking_codes=[], downstream_price_change_observed=True,
            classification="price-change-observed", restrictions_unchanged=True,
            scope=scope, currency="EUR", execution_id=self.execution.handle.execution_id,
            plan_hash=self.execution.handle.plan_hash,
            intent_hash=self.execution.handle.intent_hash,
            snapshot_hashes={
                name: hashes[key] for name, key in (
                    ("pricelabs-before", "pricelabs_before"),
                    ("nowistay-before", "nowistay_before"),
                    ("pricelabs-after", "pricelabs_after"),
                    ("nowistay-after", "nowistay_after"),
                    ("overrides-after", "override_after"),
                )},
            pricelabs_readback_classification="minmax-only-verified",
            expected_nightly_price="190", before_nightly_price="180",
            observed_nightly_price="190")
        packet["recovery"].update(
            status="no-recovery-indicated", blocking_codes=[],
            verification_status="after-state-matched",
            verification_blocking_codes=[], recovery_review_required=False,
            review_candidate=None, scope=scope, currency="EUR",
            snapshot_hashes={key: hashes[key] for key in (
                "pricelabs_before", "nowistay_before", "pricelabs_after",
                "nowistay_after", "override_before", "override_after")})
        return packet

    def test_matched_reports_still_require_manual_review(self):
        self.fixture.seal()
        self.fixture.capture()
        packet = self.matched_packet()
        with patch.object(self.execution.archive, "inspect", return_value=packet):
            result = self.assess()
        self.assertEqual(result.status, "matched-evidence-manual-review")
        self.assert_no_authority(result)

    def test_contradictory_or_extra_matched_fields_block_match(self):
        self.fixture.seal()
        self.fixture.capture()
        edits = (
            lambda p: p["verification"].update(writes_enabled=True),
            lambda p: p["recovery"].update(automatic_retry_allowed=True),
            lambda p: p["recovery"].update(rollback_authorized=True),
            lambda p: p["recovery"].update(
                blocking_codes=["approved-rollback-scope-mismatch"]),
            lambda p: p["recovery"].update(verification_status="blocked"),
            lambda p: p["verification"].update(after_state_matched=False),
            lambda p: p["verification"].update(unexpected_control="present"),
            lambda p: p["recovery"].update(unexpected_control="present"),
            lambda p: p["verification"].update(scope={"listing_id": "other"}),
            lambda p: p["recovery"].update(snapshot_hashes={"override_after": "0" * 64}),
            lambda p: p["verification"].update(observed_nightly_price="191"),
        )
        for index, edit in enumerate(edits):
            with self.subTest(index=index):
                packet = self.matched_packet()
                edit(packet)
                with patch.object(self.execution.archive, "inspect", return_value=packet):
                    result = self.assess()
                self.assertEqual(result.status, "evidence-blocked-manual-review")
                self.assert_no_authority(result)

    def test_nonaccepted_transport_never_reports_match(self):
        self.fixture.seal("not-sent")
        self.fixture.capture()
        result = self.assess()
        self.assertEqual(result.status, "transport-not-accepted")
        self.assert_no_authority(result)

    def test_archive_without_attempt_marker_stops_safely(self):
        self.fixture.seal()
        self.fixture.capture()
        marker = (Path(self.execution.archive.root) /
                  ("after_attempt_" + self.execution.handle.execution_id + ".json"))
        marker.unlink()
        with self.assertRaisesRegex(
            PilotMonitorError, "^monitor-local-evidence-unresolved$"):
            self.assess()

    def test_invalid_archive_and_inputs_have_safe_errors(self):
        with self.assertRaisesRegex(PilotMonitorError, "^monitor-input-invalid$"):
            assess_pilot_monitor(
                archive=None, journal=self.execution.journal,
                handle=self.execution.handle)
        self.fixture.seal()
        self.fixture.capture()
        with patch.object(self.execution.archive, "inspect",
                          side_effect=OSError("PRIVATE_DETAIL")):
            with self.assertRaisesRegex(
                PilotMonitorError, "^monitor-archive-unresolved$") as error:
                self.assess()
        self.assertNotIn("PRIVATE_DETAIL", str(error.exception))


if __name__ == "__main__":
    unittest.main()
