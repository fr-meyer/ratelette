import json
import tempfile
import unittest
from pathlib import Path

from ratelette.approval_ledger import (
    APPROVAL_LEDGER_SCHEMA,
    append_approval_entry,
    approval_entry_from_plan,
    approval_entry_from_plan_file,
    load_approval_entries,
    plan_hash,
    render_approval_ledger_json,
    render_approval_ledger_text,
)


PLAN = {
    "schema_version": "ratelette.plan_envelope/v1",
    "id": "plan-1",
    "mode": "review-only",
    "writes_enabled": False,
    "changes": [
        {
            "listing_id": "demo-listing",
            "stay_date": "2026-12-24",
            "before_price": "180",
            "after_price": "240",
            "currency": "EUR",
        }
    ],
}


class ApprovalLedgerTests(unittest.TestCase):
    def test_plan_hash_is_stable_for_key_order(self):
        reordered = {
            "id": "plan-1",
            "changes": PLAN["changes"],
            "writes_enabled": False,
            "mode": "review-only",
            "schema_version": "ratelette.plan_envelope/v1",
        }

        self.assertEqual(plan_hash(PLAN), plan_hash(reordered))

    def test_builds_approval_entry_from_plan(self):
        entry = approval_entry_from_plan(
            PLAN,
            approver="demo-approver",
            decision="approved",
            decided_at="2026-06-22T10:00:00Z",
            evidence_refs=["review:1"],
            note="ok",
        )

        payload = entry.as_dict()
        self.assertEqual(payload["schema_version"], APPROVAL_LEDGER_SCHEMA)
        self.assertEqual(payload["plan_id"], "plan-1")
        self.assertEqual(payload["decision"], "approved")
        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["evidence_refs"], ["review:1"])

    def test_invalid_decision_is_rejected(self):
        with self.assertRaises(ValueError):
            approval_entry_from_plan(PLAN, approver="demo-approver", decision="apply")

    def test_plan_id_is_required(self):
        with self.assertRaises(ValueError):
            approval_entry_from_plan(
                {"schema_version": "ratelette.plan_envelope/v1"},
                approver="demo",
                decision="approved",
            )

    def test_append_and_load_jsonl_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "approvals.jsonl"
            entry = approval_entry_from_plan(
                PLAN,
                approver="demo-approver",
                decision="needs-changes",
                decided_at="2026-06-22T10:00:00Z",
            )

            append_approval_entry(ledger, entry)
            loaded = load_approval_entries(ledger)

        self.assertEqual(loaded, [entry])

    def test_builds_entry_from_plan_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            plan_path.write_text(json.dumps(PLAN), encoding="utf-8")

            entry = approval_entry_from_plan_file(
                plan_path,
                approver="demo-approver",
                decision="rejected",
                decided_at="2026-06-22T10:00:00Z",
            )

        self.assertEqual(entry.plan_id, "plan-1")
        self.assertEqual(entry.decision, "rejected")

    def test_renderers_are_versioned_and_audit_only(self):
        entry = approval_entry_from_plan(
            PLAN,
            approver="demo-approver",
            decision="approved",
            decided_at="2026-06-22T10:00:00Z",
        )

        payload = json.loads(render_approval_ledger_json([entry]))
        text = render_approval_ledger_text([entry])

        self.assertEqual(payload["schema_version"], APPROVAL_LEDGER_SCHEMA)
        self.assertFalse(payload["writes_enabled"])
        self.assertIn("Writes enabled: no", text)


if __name__ == "__main__":
    unittest.main()
