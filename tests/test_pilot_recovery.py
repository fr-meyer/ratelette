import copy
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from test_pilot_journal import package
from test_pilot_verification import NOW, state
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_recovery import build_pilot_recovery_assessment
from ratelette.pilot_verification import build_pilot_readback_report


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class PilotRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.counter = 0
        self.plan = package()["approved_plan"]
        self.plan["pilot_verification_scope"] = {"property_id": "987654", "price_basis": "nightly"}
        after = {"schema_version": "ratelette.pricelabs.override_readback/v1",
            "listing_id": "demo-listing", "pms": "demo-pms", "property_id": "987654", "currency": "EUR",
            "source": "pricelabs-readonly", "mode": "read-only", "writes_enabled": False, "errors": [],
            "observed_at": "2026-09-27T10:00:30+00:00", "evidence_ref": "private/overrides-after.json",
            "overrides": [{"date": "2026-11-21", "min_price": 130, "min_price_type": "fixed",
                           "max_price": 305, "max_price_type": "fixed"}],
            "listing_price_row": {"date": "2026-11-21", "currency": "EUR", "price": "190"}}
        before = copy.deepcopy(after)
        before.update(observed_at="2026-09-27T10:00:02+00:00", evidence_ref="private/overrides-before.json")
        before["overrides"][0].update(min_price=120, max_price=300)
        before["listing_price_row"]["price"] = "180"
        self.inputs = {"approved_plan": self.plan,
            "nowistay_sources": {
                "before": "nowistay-public-rest",
                "after": "nowistay-public-rest",
            },
            "pricelabs_before": state("pricelabs", "2026-09-27T10:00:00+00:00", "180"),
            "nowistay_before": state("nowistay", "2026-09-27T10:00:00+00:00", "180"),
            "pricelabs_after": state("pricelabs", "2026-09-27T10:00:20+00:00", "190"),
            "nowistay_after": state("nowistay", "2026-09-27T10:00:40+00:00", "191"),
            "override_before": before, "override_after": after}
        self.bind_before()
        self.reserve()

    def bind_before(self):
        self.plan["pilot_rollback_scope"] = {
            "policy": "restore-existing-minmax-only", "before_override_hash": digest(self.inputs["override_before"])}

    def reserve(self, phase="accepted"):
        self.counter += 1
        journal = PilotExecutionJournal(Path(self.tmp.name) / ("journal-" + str(self.counter)))
        values = package()
        entry = approval_entry_from_plan(self.plan, approver="Example Owner", decision="approved",
            decided_at="2026-09-27T10:00:00Z", evidence_refs=["private/before.json"])
        values.update(approved_plan=self.plan, approval_entry=entry,
            gate=replace(values["gate"], plan_hash=plan_hash(self.plan),
                         approval_reference="approval-ledger:" + plan_hash(self.plan)))
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:05+00:00"):
            handle = journal.reserve(**values)
        if phase not in ("reserved", "not-sent"):
            with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:10+00:00"):
                journal.start_dispatch(handle)
        if phase not in ("reserved", "interrupted"):
            with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:15+00:00"):
                journal.record_receipt(handle, outcome=phase,
                    http_status={"accepted": 200, "rejected": 400, "unknown": 503}.get(phase))
        self.inputs.update(journal=journal, handle=handle)

    def report(self):
        with patch("ratelette.pilot_recovery._verification_now", return_value=NOW), \
             patch("ratelette.pilot_verification._verification_now", return_value=NOW):
            return build_pilot_recovery_assessment(**self.inputs)

    def assert_investigate(self, code=None):
        report = self.report()
        self.assertEqual(report["status"], "investigation-required")
        self.assertIsNone(report["review_candidate"])
        self.assertTrue(report["recovery_review_required"])
        if code is not None: self.assertEqual(report["blocking_codes"], [code])
        return report

    def test_candidate_uses_original_bounds_without_write_or_fixed_price_authority(self):
        report = self.report()
        self.assertEqual(report["status"], "recovery-review-needed")
        candidate = report["review_candidate"]
        self.assertEqual((candidate["min_price"], candidate["max_price"]), ("120", "300"))
        self.assertEqual(candidate["scope"]["stay_date"], "2026-11-21")
        self.assertEqual(candidate["scope"]["property_id"], "987654")
        self.assertIsNone(candidate["fixed_final_price"])
        self.assertNotIn("price", candidate)
        self.assertNotIn("request", candidate)
        self.assertNotIn("available", candidate)
        self.assertEqual(candidate["before_override_hash"], digest(self.inputs["override_before"]))
        self.assertEqual(candidate["current_override_hash"], digest(self.inputs["override_after"]))
        self.assertEqual(len(report["snapshot_hashes"]), 6)
        self.assertTrue(candidate["requires_new_exact_owner_approval"])
        self.assertTrue(candidate["requires_fresh_provider_readback"])
        self.assertFalse(candidate["update_children"])
        for key in ("writes_enabled", "provider_writes_enabled", "rollback_authorized",
                    "automatic_rollback_allowed", "automatic_retry_allowed", "live_pilot_complete", "automation_ready"):
            self.assertFalse(report[key])

    def test_matching_observations_do_not_indicate_recovery_or_complete_pilot(self):
        self.inputs["nowistay_after"]["items"][0]["price"] = "190"
        report = self.report()
        self.assertEqual(report["status"], "no-recovery-indicated")
        self.assertFalse(report["recovery_review_required"])
        self.assertIsNone(report["review_candidate"])
        self.assertFalse(report["live_pilot_complete"])

    def test_legacy_nowistay_sources_reach_recovery_without_collection_metadata(self):
        for phase in ("before", "after"):
            state_value = self.inputs[f"nowistay_{phase}"]
            state_value["source"] = "nowistay-readonly"
            state_value["items"][0]["source"] = "nowistay-readonly"
        self.inputs["nowistay_sources"] = {
            "before": "nowistay-readonly",
            "after": "nowistay-readonly",
        }

        report = self.report()

        self.assertEqual(report["status"], "recovery-review-needed")
        self.assertEqual(report["verification_blocking_codes"], ["downstream-price-mismatch"])
        self.assertIsNotNone(report["review_candidate"])

    def test_unchanged_original_bounds_never_produce_a_redundant_restore(self):
        self.inputs["override_before"]["overrides"][0].update(min_price=130, max_price=305)
        self.bind_before(); self.reserve()
        self.assert_investigate("unchanged-bounds-no-restore-candidate")

    def test_changing_original_evidence_after_approval_is_rejected(self):
        self.inputs["override_before"]["overrides"][0]["min_price"] = 119
        self.assert_investigate("approved-rollback-scope-mismatch")

    def test_missing_extra_or_wrong_rollback_scope_requires_new_approval(self):
        for scope in (None, {"policy": "restore-price", "before_override_hash": digest(self.inputs["override_before"])},
                      {"policy": "restore-existing-minmax-only", "before_override_hash": "0" * 64},
                      {**self.plan["pilot_rollback_scope"], "automatic": True}):
            self.plan["pilot_rollback_scope"] = scope
            self.reserve()
            self.assert_investigate("approved-rollback-scope-mismatch")

    def test_changing_full_approved_plan_is_rejected(self):
        self.plan["pilot_rollback_scope"]["policy"] = "restore-price"
        self.assert_investigate("approved-plan-mismatch")

    def test_before_scope_source_currency_and_write_errors_block_despite_hash_binding(self):
        original = copy.deepcopy(self.inputs["override_before"])
        for key, value in (("listing_id", "other"), ("property_id", "other"), ("pms", "other"),
                           ("currency", "USD"), ("source", "manual"), ("mode", "write"),
                           ("writes_enabled", True), ("errors", ["private provider error"]),
                           ("schema_version", "other"), ("evidence_ref", "")):
            with self.subTest(key=key):
                self.inputs["override_before"] = copy.deepcopy(original)
                self.inputs["override_before"][key] = value
                self.bind_before(); self.reserve()
                self.assert_investigate("before-overrides-invalid")

    def test_before_override_must_be_recent_before_dispatch_and_follow_listing_read(self):
        original = copy.deepcopy(self.inputs["override_before"])
        for stamp in ("2026-09-27T09:54:59Z", "2026-09-27T10:00:11Z",
                      "2026-09-27T09:59:59Z", "2026-09-27T10:00:02", "invalid"):
            self.inputs["override_before"] = copy.deepcopy(original)
            self.inputs["override_before"]["observed_at"] = stamp
            self.bind_before(); self.reserve()
            self.assert_investigate("before-overrides-invalid")

    def test_original_override_requires_one_explicit_existing_row(self):
        original = copy.deepcopy(self.inputs["override_before"])
        for rows in ([], original["overrides"] * 2, [{}], None):
            self.inputs["override_before"] = copy.deepcopy(original)
            self.inputs["override_before"]["overrides"] = rows
            self.bind_before(); self.reserve()
            self.assert_investigate("before-overrides-invalid")

    def test_original_fixed_final_price_unknown_controls_and_invalid_bounds_block(self):
        original = copy.deepcopy(self.inputs["override_before"])
        for key, value in (("price", 180), ("price", True), ("price_type", "fixed"),
                           ("min_price", 0), ("min_price", True), ("min_price", 301),
                           ("max_price", -1), ("min_price_type", "percent"),
                           ("final_price", 180), ("update_children", True), ("min_stay", 3),
                           ("date", "2026-11-22"), ("currency", "USD")):
            with self.subTest(key=key, value=value):
                self.inputs["override_before"] = copy.deepcopy(original)
                self.inputs["override_before"]["overrides"][0][key] = value
                self.bind_before(); self.reserve()
                self.assert_investigate("before-overrides-invalid")

    def test_missing_bound_cannot_be_replaced_by_observed_nightly_price(self):
        del self.inputs["override_before"]["overrides"][0]["min_price"]
        self.bind_before(); self.reserve()
        self.assert_investigate("before-overrides-invalid")

    def test_prior_listing_evidence_must_match_normalized_before_price(self):
        self.inputs["override_before"]["listing_price_row"]["price"] = "179"
        self.bind_before(); self.reserve()
        self.assert_investigate("before-overrides-invalid")

    def test_nonprice_verification_failures_never_produce_restore_candidate(self):
        original = copy.deepcopy({k: v for k, v in self.inputs.items() if k not in ("journal", "handle")})
        cases = (("nowistay_after", "available", False, "restrictions-changed"),
                 ("nowistay_after", "min_stay", 3, "restrictions-changed"),
                 ("nowistay_before", "available", False, "pilot-date-not-open"),
                 ("nowistay_before", "price", "179", "before-price-basis-mismatch"),
                 ("pricelabs_after", "currency", "USD", "pricelabs-after-invalid"),
                 ("nowistay_after", "observed_at", "2026-09-27T09:00:00Z", "nowistay-after-invalid"))
        for section, key, value, code in cases:
            with self.subTest(section=section, key=key):
                for name, data in original.items(): self.inputs[name] = copy.deepcopy(data)
                self.inputs[section]["items"][0][key] = value
                self.assert_investigate(code)

    def test_ambiguous_or_drifted_current_bounds_never_produce_candidate(self):
        self.inputs["override_after"]["overrides"][0]["min_price"] = 131
        self.assert_investigate("pricelabs-overrides-invalid")
        self.inputs["override_after"]["overrides"][0].update(min_price=130, price_type="fixed")
        self.assert_investigate("pricelabs-overrides-invalid")

    def test_unknown_rejected_not_sent_reserved_and_interrupted_transport_require_investigation(self):
        for phase in ("unknown", "rejected", "not-sent", "reserved", "interrupted"):
            with self.subTest(phase=phase):
                self.reserve(phase)
                self.assert_investigate("transport-unresolved")

    def test_invalid_journal_handle_is_not_accepted(self):
        self.inputs["handle"] = replace(self.inputs["handle"], intent_hash="0" * 64)
        self.assert_investigate("journal-unresolved")

    def test_raw_provider_errors_are_not_exposed(self):
        self.inputs["nowistay_after"]["errors"] = ["PRIVATE_PROVIDER_DETAIL_456"]
        report = self.assert_investigate("nowistay-after-invalid")
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL_456", json.dumps(report))

    def test_original_zero_price_sentinel_is_allowed_without_fixed_final_target(self):
        self.inputs["override_before"]["overrides"][0]["price"] = 0
        self.bind_before(); self.reserve()
        self.assertEqual(self.report()["status"], "recovery-review-needed")

    def test_freezing_inputs_prevents_candidate_and_digest_drift(self):
        old_hash = digest(self.inputs["override_before"])
        def compare(**inputs):
            self.inputs["override_before"]["overrides"][0]["min_price"] = 1
            self.plan["pilot_rollback_scope"]["before_override_hash"] = "0" * 64
            return build_pilot_readback_report(**inputs)
        with patch("ratelette.pilot_recovery.build_pilot_readback_report", side_effect=compare):
            report = self.report()
        self.assertEqual(report["status"], "recovery-review-needed")
        self.assertEqual(report["review_candidate"]["min_price"], "120")
        self.assertEqual(report["review_candidate"]["before_override_hash"], old_hash)


    def test_unapproved_after_state_controls_never_match_or_produce_recovery(self):
        original = copy.deepcopy(self.inputs["override_after"])
        for section in ("overrides", "listing_price_row"):
            for key, value in (("min_stay", 3), ("available", False), ("update_children", False),
                               ("unknown_control", None)):
                for price in ("190", "191"):
                    with self.subTest(section=section, key=key, downstream=price):
                        self.inputs["override_after"] = copy.deepcopy(original)
                        row = self.inputs["override_after"][section]
                        if section == "overrides": row = row[0]
                        row[key] = value
                        self.inputs["nowistay_after"]["items"][0]["price"] = price
                        self.assert_investigate("pricelabs-overrides-invalid")

    def test_original_listing_price_row_cannot_hide_additional_controls(self):
        self.inputs["override_before"]["listing_price_row"]["update_children"] = False
        self.bind_before(); self.reserve()
        self.assert_investigate("before-overrides-invalid")


if __name__ == "__main__":
    unittest.main()
