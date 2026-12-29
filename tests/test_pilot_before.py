"""Synthetic one-date before-admission checks; no provider write or journal."""
import copy
import unittest
from datetime import datetime, timedelta, timezone

import test_pilot_collection as collection_fixtures
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_before import PilotBeforeError, check_pilot_before
from ratelette.pilot_collection import CollectedPilotEvidence, LEGACY_SCHEMA, _canonical, _digest
from ratelette.pilot_package import PilotApprovalPackage
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
)


class PilotBeforeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = collection_fixtures.PilotCollectionTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.before = self.fixture.collect("before")
        self.batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo", pms="channex",
            overrides=[PriceLabsClearFinalPriceKeepMinMaxOverride(
                date="2026-11-21", currency="EUR", min_price="130",
                max_price="305", reason="synthetic bounds")])
        request = {"method": "POST", "path": self.batch.path(), "body": self.batch.as_body()}
        self.plan = {
            "id": "synthetic-before", "mode": "review-only", "writes_enabled": False,
            "approval_status": "reviewable", "approval_blockers": [],
            "changes": [{"listing_id": "demo", "stay_date": "2026-11-21",
                         "currency": "EUR", "local_min": "130", "local_max": "305"}],
            "pilot_scope": {
                "provider": "pricelabs", "listing_id": "demo", "pms": "channex",
                "exact_dates": ["2026-11-21"], "max_dates": 1,
                "request_hash": _digest(request),
                "after_snapshot_path": "private/after.json",
            },
            "pilot_verification_scope": {"property_id": "987654", "price_basis": "nightly"},
        }
        self.entry = approval_entry_from_plan(
            self.plan, approver="Synthetic", decision="approved",
            decided_at="2026-09-28T00:00:00Z", evidence_refs=["synthetic/before"])
        self.package = self.make_package()

    def make_package(self, plan=None, entry=None):
        plan = self.plan if plan is None else plan
        entry = self.entry if entry is None else entry
        return PilotApprovalPackage(_canonical(plan), _canonical(entry.as_dict()),
                                    plan_hash(plan), plan_hash(entry.as_dict()))

    def changed_packet(self, edit):
        data = copy.deepcopy(self.before.as_dict())
        edit(data)
        data["snapshot_hashes"] = {
            "pricelabs": _digest(data["source_snapshots"]["pricelabs"]),
            "nowistay": _digest(data["source_snapshots"]["nowistay"]),
            "pricelabs_state": _digest(data["pricelabs_state"]),
            "nowistay_state": _digest(data["nowistay_state"]),
            "override_state": _digest(data["override_state"]),
        }
        return CollectedPilotEvidence(_canonical(data))

    def test_exact_fresh_before_is_evidence_only(self):
        calls = len(self.fixture.opener.calls)
        result = check_pilot_before(
            package=self.package, batch=self.batch, before=self.before)
        self.assertEqual(result.plan_hash, plan_hash(self.plan))
        self.assertEqual(result.collection_hash, self.before.record_hash)
        self.assertEqual(result.stay_date, "2026-11-21")
        self.assertIs(result.writes_enabled, False)
        self.assertIs(result.provider_writes_enabled, False)
        self.assertIs(result.source_authentication_proven, False)
        self.assertIs(result.automatic_retry_allowed, False)
        self.assertEqual(len(self.fixture.opener.calls), calls)

    def test_legacy_label_on_current_rest_evidence_blocks_before_reservation(self):
        relabeled = self.changed_packet(
            lambda data: data.update(schema_version=LEGACY_SCHEMA))
        with self.assertRaisesRegex(PilotBeforeError, "^before-admission-blocked$"):
            check_pilot_before(package=self.package, batch=self.batch, before=relabeled)

    def test_stale_and_future_collection_block(self):
        completed = datetime.fromisoformat(
            self.before.as_dict()["collection_completed_at"])
        for current in (completed + timedelta(minutes=11),
                        completed - timedelta(seconds=1)):
            with self.subTest(current=current), self.assertRaisesRegex(
                PilotBeforeError, "^before-admission-blocked$"
            ):
                check_pilot_before(package=self.package, batch=self.batch,
                                   before=self.before, now=current)

    def test_plan_or_approval_tampering_blocks(self):
        changed = copy.deepcopy(self.plan)
        changed["pilot_scope"]["request_hash"] = "0" * 64
        reapproved = approval_entry_from_plan(
            changed, approver="Synthetic", decision="approved",
            decided_at="2026-09-28T00:00:00Z", evidence_refs=["synthetic/before"])
        with self.assertRaises(PilotBeforeError):
            check_pilot_before(package=self.make_package(plan=changed, entry=reapproved),
                               batch=self.batch, before=self.before)
        changed = copy.deepcopy(self.plan)
        changed["changes"][0]["fixed_final_price_owner_exception"] = True
        with self.assertRaises(PilotBeforeError):
            check_pilot_before(package=self.make_package(plan=changed),
                               batch=self.batch, before=self.before)
        forged = PilotApprovalPackage(
            self.package._plan_json, self.package._entry_json,
            "0" * 64, self.package.entry_hash)
        with self.assertRaises(PilotBeforeError):
            check_pilot_before(package=forged, batch=self.batch,
                               before=self.before)

    def test_scope_route_and_normalized_state_tampering_block(self):
        edits = (
            lambda data: data["scope"].update(stay_date="2026-11-22"),
            lambda data: data["provenance"]["nowistay"][-1].update(
                route="/public/v1/properties/42/calendar"),
            lambda data: data["provenance"]["pricelabs"][0].update(method="POST"),
            lambda data: data["pricelabs_state"]["items"][0].update(currency="USD"),
            lambda data: data["override_state"]["overrides"][0].update(price=180),
        )
        for edit in edits:
            with self.subTest(edit=edit), self.assertRaisesRegex(
                PilotBeforeError, "^before-admission-blocked$"
            ):
                check_pilot_before(
                    package=self.package, batch=self.batch,
                    before=self.changed_packet(edit))


    def test_non_mapping_override_state_returns_safe_block(self):
        invalid = self.changed_packet(
            lambda data: data.update(override_state=[]))
        with self.assertRaisesRegex(PilotBeforeError, "^before-admission-blocked$"):
            check_pilot_before(package=self.package, batch=self.batch, before=invalid)


if __name__ == "__main__":
    unittest.main()
