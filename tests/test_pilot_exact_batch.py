"""Synthetic exact pilot request construction; no provider or journal calls."""
import copy
import unittest

import test_pilot_before as support
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_collection import _canonical
from ratelette.pilot_before import check_pilot_before
from ratelette.pilot_exact_batch import (
    PilotExactBatchError, build_pilot_exact_minmax_batch,
)
from ratelette.pilot_package import PilotApprovalPackage


class PilotExactBatchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotBeforeTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def package(self, plan):
        entry = approval_entry_from_plan(
            plan, approver="Synthetic", decision="approved",
            decided_at="2026-09-28T00:00:00Z",
            evidence_refs=["synthetic/before"])
        return PilotApprovalPackage(
            _canonical(plan), _canonical(entry.as_dict()),
            plan_hash(plan), plan_hash(entry.as_dict()))

    def build(self, **changed):
        args = {"package": self.fixture.package, "reason": "synthetic bounds"}
        args.update(changed)
        return build_pilot_exact_minmax_batch(**args)

    def test_exact_approved_request_reconstructed_without_provider_call(self):
        calls = len(self.fixture.fixture.opener.calls)
        result = self.build()
        self.assertEqual(result.as_body(), self.fixture.batch.as_body())
        self.assertEqual(result.path(), self.fixture.batch.path())
        self.assertEqual(result.dates(), ["2026-11-21"])
        admitted = check_pilot_before(
            package=self.fixture.package, batch=result, before=self.fixture.before)
        self.assertEqual(admitted.plan_hash, self.fixture.package.plan_hash)
        self.assertEqual(len(self.fixture.fixture.opener.calls), calls)
        self.assertFalse(hasattr(result, "request"))
        self.assertFalse(hasattr(result, "live_write_approved"))

    def test_wrong_reason_or_nonascii_reason_blocks_exact_request(self):
        for reason in ("wrong reason", "prix fixé", "", "x" * 257):
            with self.subTest(reason=reason), self.assertRaisesRegex(
                PilotExactBatchError, "^pilot-exact-batch-blocked$"):
                self.build(reason=reason)

    def test_wrong_scope_or_multiple_dates_blocks(self):
        for edit in (
            lambda p: p["pilot_scope"].update(pms="other"),
            lambda p: p["pilot_scope"].update(request_hash="0" * 64),
            lambda p: p["pilot_scope"].update(max_dates=True),
            lambda p: p["changes"].append(copy.deepcopy(p["changes"][0])),
            lambda p: p["changes"][0].update(fixed_final_price_owner_exception=True),
            lambda p: p["changes"][0].update(min_price="140"),
            lambda p: p["changes"][0].update(local_min="0"),
            lambda p: p["pilot_verification_scope"].update(property_id="other"),
        ):
            plan = copy.deepcopy(self.fixture.plan)
            edit(plan)
            with self.subTest(edit=edit), self.assertRaisesRegex(
                PilotExactBatchError, "^pilot-exact-batch-blocked$"):
                self.build(package=self.package(plan))

    def test_changed_ledger_binding_blocks(self):
        package = self.fixture.package
        forged = PilotApprovalPackage(
            package._plan_json, package._entry_json,
            package.plan_hash, "0" * 64)
        with self.assertRaisesRegex(
            PilotExactBatchError, "^pilot-exact-batch-blocked$"):
            self.build(package=forged)


if __name__ == "__main__":
    unittest.main()
