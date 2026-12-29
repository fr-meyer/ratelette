import copy
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from test_pilot_journal import package
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_verification import build_pilot_readback_report

NOW = datetime(2026, 9, 27, 10, 1, tzinfo=timezone.utc)


def state(provider, stamp, price):
    source = "nowistay-public-rest" if provider == "nowistay" else "pricelabs-readonly"
    row = {"listing_id": "demo-listing", "stay_date": "2026-11-21", "currency": "EUR",
           "price": price, "source": source, "evidence_ref": "private/snapshot.json", "observed_at": stamp}
    data = {"schema_version": "ratelette." + provider + ".current_state/v1", "listing_id": "demo-listing",
            "property_id": "987654", "source": source, "observed_at": stamp, "errors": [], "items": [row]}
    if provider == "pricelabs":
        data.update(pms="demo-pms", mode="read-only", writes_enabled=False);row["pms"] = "demo-pms"
    else:
        row.update(available=True, min_stay=2)
    return data


class PilotVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.journal = PilotExecutionJournal(Path(self.tmp.name) / "journal")
        self.values = package()
        self.plan = self.values["approved_plan"]
        self.plan["pilot_verification_scope"] = {"property_id": "987654", "price_basis": "nightly"}
        self.approve_and_reserve()
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:10+00:00"):
            self.journal.start_dispatch(self.handle)
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:15+00:00"):
            self.journal.record_receipt(self.handle, outcome="accepted", http_status=200)
        self.inputs = {
            "journal": self.journal, "handle": self.handle, "approved_plan": self.plan,
            "nowistay_sources": {
                "before": "nowistay-public-rest",
                "after": "nowistay-public-rest",
            },
            "pricelabs_before": state("pricelabs", "2026-09-27T10:00:00+00:00", "180"),
            "nowistay_before": state("nowistay", "2026-09-27T10:00:00+00:00", "180"),
            "pricelabs_after": state("pricelabs", "2026-09-27T10:00:20+00:00", "190"),
            "nowistay_after": state("nowistay", "2026-09-27T10:00:40+00:00", "190"),
            "override_after": {"schema_version": "ratelette.pricelabs.override_readback/v1",
                "listing_id": "demo-listing", "pms": "demo-pms", "property_id": "987654", "currency": "EUR",
                "source": "pricelabs-readonly", "mode": "read-only", "writes_enabled": False, "errors": [],
                "observed_at": "2026-09-27T10:00:30+00:00", "evidence_ref": "private/overrides.json",
                "overrides": [{"date": "2026-11-21", "min_price": 130, "min_price_type": "fixed",
                               "max_price": 305, "max_price_type": "fixed"}],
                "listing_price_row": {"date": "2026-11-21", "currency": "EUR", "price": "190"}},
        }

    def approve_and_reserve(self):
        entry = approval_entry_from_plan(self.plan, approver="Example Owner", decision="approved",
                    decided_at="2026-09-27T10:00:00Z", evidence_refs=["private/before.json"])
        self.values.update(approved_plan=self.plan, approval_entry=entry,
            gate=replace(self.values["gate"], plan_hash=plan_hash(self.plan), approval_reference="approval-ledger:" + plan_hash(self.plan)))
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:05+00:00"):
            self.handle = self.journal.reserve(**self.values)

    def report(self, inputs=None):
        with patch("ratelette.pilot_verification._verification_now", return_value=NOW):
            return build_pilot_readback_report(**(inputs or self.inputs))

    def assert_blocked(self, inputs=None, code=None):
        result = self.report(inputs)
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["after_state_matched"])
        self.assertFalse(result["automation_ready"])
        self.assertFalse(result["automatic_retry_allowed"])
        if code:self.assertEqual(result["blocking_codes"], [code])
        return result

    def test_changed_price_matches_both_providers_without_claiming_authority(self):
        result = self.report()
        self.assertEqual(result["status"], "after-state-matched")
        self.assertTrue(result["downstream_price_change_observed"])
        self.assertEqual(result["observed_nightly_price"], "190")
        self.assertEqual(result["scope"]["property_id"], "987654")
        self.assertEqual(len(result["snapshot_hashes"]), 5)
        self.assertTrue(result["restrictions_unchanged"])
        for key in ("automation_ready", "live_pilot_complete", "writes_enabled", "provider_writes_enabled",
                    "automatic_retry_allowed", "changed_price_propagation_proven"):
            self.assertFalse(result[key])

    def test_unchanged_price_is_a_rehearsal(self):
        for key in ("pricelabs_before", "nowistay_before"):
            self.inputs[key]["items"][0]["price"] = "190"
        result = self.report()
        self.assertEqual(result["classification"], "unchanged-price-rehearsal")
        self.assertFalse(result["downstream_price_change_observed"])
        self.assertFalse(result["changed_price_propagation_proven"])

    def test_explicit_legacy_nowistay_source_contract_is_supported(self):
        inputs = copy.deepcopy(self.inputs)
        inputs["journal"] = self.journal
        inputs["nowistay_sources"] = {
            "before": "nowistay-readonly",
            "after": "nowistay-readonly",
        }
        for phase in ("before", "after"):
            state_value = inputs[f"nowistay_{phase}"]
            state_value["source"] = "nowistay-readonly"
            state_value["items"][0]["source"] = "nowistay-readonly"

        result = self.report(inputs)

        self.assertEqual(result["status"], "after-state-matched")
        self.assertEqual(result["blocking_codes"], [])

    def test_missing_nowistay_source_contract_fails_closed(self):
        inputs = copy.deepcopy(self.inputs)
        inputs["journal"] = self.journal
        inputs.pop("nowistay_sources")

        self.assert_blocked(inputs, "nowistay-source-contract-invalid")

    def test_closed_before_date_is_blocked(self):
        self.inputs["nowistay_before"]["items"][0]["available"] = False
        self.assert_blocked(code="pilot-date-not-open")

    def test_restriction_change_is_blocked(self):
        for key, value in (("available", False), ("min_stay", 3)):
            with self.subTest(key=key):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs["nowistay_after"]["items"][0][key] = value
                self.assert_blocked(inputs, "restrictions-changed")

    def test_missing_or_invalid_restrictions_are_not_inferred(self):
        for key, value in (("available", None), ("min_stay", None), ("min_stay", True), ("min_stay", "2")):
            inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
            inputs["nowistay_after"]["items"][0][key] = value
            self.assert_blocked(inputs, "nowistay-after-invalid")

    def test_wrong_scope_currency_source_and_schema_are_blocked(self):
        for provider in ("pricelabs", "nowistay"):
            for key, value in (("listing_id", "other"), ("property_id", "987655"), ("schema_version", "other"), ("source", "manual")):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs[provider + "_after"][key] = value
                self.assert_blocked(inputs, provider + "-after-invalid")
            for key, value in (("listing_id", "other"), ("stay_date", "2026-11-22"), ("currency", "USD"), ("source", "manual"), ("evidence_ref", "")):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs[provider + "_after"]["items"][0][key] = value
                self.assert_blocked(inputs, provider + "-after-invalid")
        self.inputs["pricelabs_after"]["pms"] = "other"
        self.assert_blocked(code="pricelabs-after-invalid")

    def test_duplicate_missing_extra_dates_are_blocked(self):
        for provider in ("pricelabs", "nowistay"):
            for items in ([], self.inputs[provider + "_after"]["items"] * 2):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs[provider + "_after"]["items"] = items
                self.assert_blocked(inputs, provider + "-after-invalid")

    def test_pre_dispatch_stale_future_and_naive_timestamps_are_blocked(self):
        for provider in ("pricelabs", "nowistay"):
            for stamp in ("2026-09-27T09:55:00Z", "2026-09-27T10:00:09Z", "2026-09-27T10:00:14Z",
                          "2026-09-27T10:01:01Z", "2026-09-27T10:00:20", "invalid"):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs[provider + "_after"]["observed_at"] = stamp
                inputs[provider + "_after"]["items"][0]["observed_at"] = stamp
                self.assert_blocked(inputs, provider + "-after-invalid")

    def test_before_evidence_must_precede_dispatch_and_be_recent(self):
        for stamp in ("2026-09-27T09:49:59Z", "2026-09-27T10:00:11Z"):
            inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
            inputs["pricelabs_before"]["observed_at"] = stamp
            inputs["pricelabs_before"]["items"][0]["observed_at"] = stamp
            self.assert_blocked(inputs, "pricelabs-before-invalid")

    def test_row_timestamp_cannot_exceed_envelope(self):
        self.inputs["pricelabs_after"]["items"][0]["observed_at"] = "2026-09-27T10:00:21Z"
        self.assert_blocked(code="pricelabs-after-invalid")

    def test_downstream_observation_must_follow_pricelabs_and_override_reads(self):
        self.inputs["nowistay_after"]["items"][0]["observed_at"] = "2026-09-27T10:00:25Z"
        self.assert_blocked(code="downstream-observed-too-early")

    def test_downstream_mismatch_is_blocked(self):
        self.inputs["nowistay_after"]["items"][0]["price"] = "191"
        self.assert_blocked(code="downstream-price-mismatch")

    def test_before_price_basis_must_match(self):
        self.inputs["nowistay_before"]["items"][0]["price"] = "179"
        self.assert_blocked(code="before-price-basis-mismatch")

    def test_wrong_override_scope_bound_units_and_currency_are_blocked(self):
        for key, value in (("listing_id", "other"), ("property_id", "other"), ("pms", "other"), ("currency", "USD")):
            inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
            inputs["override_after"][key] = value;self.assert_blocked(inputs, "pricelabs-overrides-invalid")
        for key, value in (("date", "2026-11-22"), ("min_price", 131), ("max_price", 304),
                           ("min_price_type", "percent"), ("price_type", "fixed"), ("currency", "USD")):
            inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
            inputs["override_after"]["overrides"][0][key] = value
            self.assert_blocked(inputs, "pricelabs-overrides-invalid")

    def test_ambiguous_floor_echo_needs_computed_evidence(self):
        self.inputs["override_after"]["overrides"][0]["price"] = "130"
        self.inputs["override_after"]["listing_price_row"]["price"] = "130"
        self.inputs["pricelabs_after"]["items"][0]["price"] = "130"
        self.inputs["nowistay_after"]["items"][0]["price"] = "130"
        self.assert_blocked(code="pricelabs-override-ambiguous")
        self.inputs["override_after"]["listing_price_row"]["computed_price"] = "120"
        result = self.report();self.assertEqual(result["status"], "after-state-matched")
        self.assertEqual(result["pricelabs_readback_classification"], "floor-clamp-verified")

    def test_unproven_below_floor_price_is_blocked(self):
        self.inputs["override_after"]["listing_price_row"]["price"] = "120"
        self.inputs["pricelabs_after"]["items"][0]["price"] = "120"
        self.inputs["nowistay_after"]["items"][0]["price"] = "120"
        self.assert_blocked(code="pricelabs-final-price-unproven")

    def test_conflicting_aliases_or_hidden_fixed_price_are_blocked(self):
        for section, key, value in (("overrides", "final_price", "190"), ("listing_price_row", "final_price", "190")):
            inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
            row = inputs["override_after"][section]
            if section == "overrides":row = row[0]
            row[key] = value
            if section == "listing_price_row":row["final"] = "191"
            self.assert_blocked(inputs, "pricelabs-override-ambiguous")
        self.inputs["override_after"]["listing_price_row"].update(computed_price="180", customized_price="181")
        self.assert_blocked(code="pricelabs-override-ambiguous")

    def test_zero_bool_nonfinite_and_missing_prices_are_blocked(self):
        for value in (None, True, False, "NaN", "Infinity", "-1", "0"):
            inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
            inputs["nowistay_after"]["items"][0]["price"] = value
            self.assert_blocked(inputs)

    def test_provider_errors_do_not_leak_into_report(self):
        self.inputs["pricelabs_after"]["errors"] = [{"message": "private-provider-error-secret"}]
        result = self.assert_blocked(code="pricelabs-after-invalid")
        self.assertNotIn("private-provider-error-secret", json.dumps(result))
        self.assertNotIn("snapshot_hashes", result)

    def test_live_write_flags_are_blocked(self):
        self.inputs["nowistay_after"]["provider_writes_enabled"] = True
        self.assert_blocked(code="nowistay-after-invalid")

    def test_approved_verification_scope_is_required_and_hash_bound(self):
        self.inputs["approved_plan"] = copy.deepcopy(self.plan)
        self.inputs["approved_plan"]["pilot_verification_scope"]["property_id"] = "987655"
        self.assert_blocked(code="approved-plan-mismatch")
        # Journal itself still accepts old plans; they cannot certify readback.
        other = package();other_journal = PilotExecutionJournal(Path(self.tmp.name) / "other")
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:05Z"):
            handle = other_journal.reserve(**other)
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:10Z"):
            other_journal.start_dispatch(handle)
        with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:15Z"):
            other_journal.record_receipt(handle, outcome="accepted", http_status=200)
        inputs = {**self.inputs, "journal": other_journal, "handle": handle, "approved_plan": other["approved_plan"]}
        self.assert_blocked(inputs, "approved-verification-scope-missing")

    def test_unresolved_dispatch_and_unknown_receipt_cannot_be_certified(self):
        for outcome in (None, "unknown", "not-sent"):
            root = Path(self.tmp.name) / (outcome or "no-receipt");journal = PilotExecutionJournal(root)
            with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:05Z"):
                handle = journal.reserve(**self.values)
            if outcome != "not-sent":
                with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:10Z"):
                    journal.start_dispatch(handle)
            if outcome:
                with patch("ratelette.pilot_journal._now", return_value="2026-09-27T10:00:15Z"):
                    journal.record_receipt(handle, outcome=outcome)
            inputs = {**self.inputs, "journal": journal, "handle": handle}
            self.assert_blocked(inputs, "transport-unresolved")

    def test_tampered_journal_is_blocked(self):
        path = self.journal.root / ("plan_" + self.handle.plan_hash + ".json")
        path.write_text("{}")
        self.assert_blocked(code="journal-unresolved")

    def test_evidence_is_frozen_before_comparison_and_hashes_remain_bound(self):
        from ratelette.pricelabs_writer import classify_minmax_only_readback
        expected = self.report()["snapshot_hashes"]
        def mutate_originals(**kwargs):
            self.inputs["pricelabs_after"]["items"][0]["price"] = "199"
            self.inputs["nowistay_after"]["items"][0]["price"] = "199"
            return classify_minmax_only_readback(**kwargs)
        with patch("ratelette.pilot_verification.classify_minmax_only_readback", side_effect=mutate_originals):
            result = self.report()
        self.assertEqual(result["status"], "after-state-matched")
        self.assertEqual(result["observed_nightly_price"], "190")
        self.assertEqual(result["snapshot_hashes"], expected)

    def test_booked_or_unknown_raw_status_cannot_override_available_boolean(self):
        for provider_phase in ("nowistay_before", "nowistay_after"):
            for value in ("booked", "closed", "unknown", True):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs[provider_phase]["items"][0]["raw_status"] = value
                self.assert_blocked(inputs)

    def test_override_row_timestamp_cannot_hide_stale_or_pre_receipt_data(self):
        for section in ("overrides", "listing_price_row"):
            for stamp in ("2026-09-27T10:00:14Z", "2026-09-27T10:00:31Z", "2026-09-27T10:00:20"):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                row = inputs["override_after"][section]
                if section == "overrides":row = row[0]
                row["observed_at"] = stamp
                self.assert_blocked(inputs, "pricelabs-overrides-invalid")


    def test_after_override_rejects_restriction_fields_even_when_prices_match(self):
        for key, value in (("min_stay", 3), ("minimum_stay", 3), ("available", False),
                           ("availability", "closed")):
            with self.subTest(key=key):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs["override_after"]["overrides"][0][key] = value
                self.assert_blocked(inputs, "pricelabs-overrides-invalid")

    def test_after_override_rejects_write_and_unknown_fields_even_if_false_or_null(self):
        for key, value in (("update_children", True), ("update_children", False),
                           ("provider_writes_enabled", False), ("unknown_control", None),
                           ("nested_controls", {"min_stay": 3})):
            with self.subTest(key=key, value=value):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs["override_after"]["overrides"][0][key] = value
                self.assert_blocked(inputs, "pricelabs-overrides-invalid")

    def test_listing_price_row_rejects_additional_controls(self):
        for key, value in (("min_stay", 3), ("available", False), ("update_children", False),
                           ("unknown_control", None)):
            with self.subTest(key=key):
                inputs = copy.deepcopy(self.inputs);inputs["journal"] = self.journal
                inputs["override_after"]["listing_price_row"][key] = value
                self.assert_blocked(inputs, "pricelabs-overrides-invalid")

    def test_supported_override_and_listing_financial_fields_remain_usable(self):
        row = self.inputs["override_after"]["overrides"][0]
        row.update(currency="EUR", observed_at="2026-09-27T10:00:25Z", price=0, price_type="")
        computed = ("computed_price", "customized_price", "recommended_price", "unclamped_price",
                    "price_before_minmax", "price_before_min_max")
        row.update({key: "190" for key in computed})
        listing = self.inputs["override_after"]["listing_price_row"]
        listing.update(observed_at="2026-09-27T10:00:25Z")
        listing.update({key: "190" for key in (*computed, "final_price", "final", "listing_override", "listing_price")})
        self.assertEqual(self.report()["status"], "after-state-matched")
