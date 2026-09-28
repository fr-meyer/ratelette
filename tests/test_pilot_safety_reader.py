"""Synthetic private safety report loading; no network or provider writes."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ratelette.approval_ledger import plan_hash
from ratelette.pilot_safety_reader import (
    PilotSafetyReadError, load_private_pilot_safety_report,
)
from ratelette.safety_policy import PLAN_SAFETY_REPORT_SCHEMA, PlanSafetyPolicy


class PilotSafetyReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-safety-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "private"
        self.root.mkdir(mode=0o700)
        self.path = self.root / "safety.json"
        self.report = {
            "schema_version": PLAN_SAFETY_REPORT_SCHEMA,
            "plan_id": "exact-plan",
            "reference_date": "2026-09-28",
            "status": "reviewable",
            "approval_blocked": False,
            "blocking_codes": [],
            "policy": PlanSafetyPolicy().as_dict(),
            "summary": {"issues": 0, "approval_blocked": 0, "counts": {}},
            "issues": [],
        }
        self.write(json.dumps(self.report))

    def write(self, value):
        self.path.write_text(value, encoding="utf-8")
        self.path.chmod(0o600)

    def load(self, **changed):
        args = {
            "root": self.root,
            "report_file": "safety.json",
            "expected_report_hash": plan_hash(self.report),
            "expected_plan_hash": "a" * 64,
            "expected_plan_id": "exact-plan",
            "expected_reference_date": "2026-09-28",
        }
        args.update(changed)
        return load_private_pilot_safety_report(**args)

    def test_exact_private_report_is_frozen_and_confers_no_send_authority(self):
        loaded = self.load()
        self.assertEqual(loaded.report_hash, plan_hash(self.report))
        self.assertEqual(loaded.bound_plan_hash, "a" * 64)
        self.assertFalse(loaded.writes_enabled)
        self.assertFalse(loaded.provider_writes_enabled)
        edited = loaded.report()
        edited["status"] = "changed"
        self.assertEqual(loaded.report()["status"], "reviewable")
        self.write('{"changed":true}')
        self.assertEqual(loaded.report()["plan_id"], "exact-plan")

    def test_changed_external_hash_plan_or_date_blocks(self):
        for changed in (
            {"expected_report_hash": "0" * 64},
            {"expected_plan_hash": "invalid"},
            {"expected_plan_id": "another-plan"},
            {"expected_reference_date": "2026-09-27"},
        ):
            with self.subTest(changed=changed), self.assertRaises(PilotSafetyReadError):
                self.load(**changed)
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-reference-invalid$"):
            self.load(expected_reference_date="2026-9-28")

    def test_blocked_or_malformed_report_cannot_be_pinned(self):
        blocked = dict(self.report, approval_blocked=True, status="approval-blocked")
        self.write(json.dumps(blocked))
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-report-invalid$"):
            self.load(expected_report_hash=plan_hash(blocked))
        self.write('{"plan_id":"one","plan_id":"two"}')
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-report-invalid$"):
            self.load()

    def test_custom_valid_policy_is_pinned_but_malformed_policy_blocks(self):
        custom = dict(self.report)
        custom["policy"] = PlanSafetyPolicy(max_delta_percent="0.15").as_dict()
        self.write(json.dumps(custom))
        loaded = self.load(expected_report_hash=plan_hash(custom))
        self.assertEqual(loaded.report()["policy"]["max_delta_percent"], "0.15")
        custom["policy"]["near_term_days"] = True
        self.write(json.dumps(custom))
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-report-invalid$"):
            self.load(expected_report_hash=plan_hash(custom))
        custom["policy"] = PlanSafetyPolicy().as_dict()
        custom["policy"]["max_delta_percent"] = "NaN"
        self.write(json.dumps(custom))
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-report-invalid$"):
            self.load(expected_report_hash=plan_hash(custom))

    def test_missing_and_unreadable_paths_return_safe_file_error(self):
        missing_root = self.root / "missing-private"
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
            self.load(root=missing_root)
        self.path.unlink()
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
            self.load()
        with patch(
            "ratelette.pilot_safety_reader._private_root",
            side_effect=PermissionError("private root path"),
        ):
            with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
                self.load()
        with patch(
            "ratelette.pilot_safety_reader._private_file",
            side_effect=PermissionError("private report path"),
        ):
            with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
                self.load()

    def test_private_file_boundary_rejects_symlink_and_public_mode(self):
        other = Path(self.tmp.name) / "other.json"
        other.write_text(json.dumps(self.report), encoding="utf-8")
        other.chmod(0o600)
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
            self.load()
        self.path.unlink()
        self.write(json.dumps(self.report))
        self.path.chmod(0o644)
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
            self.load()
        self.path.chmod(0o600)
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
            self.load(report_file="../safety.json")
        with self.assertRaisesRegex(PilotSafetyReadError, "^safety-file-unsafe$"):
            self.load(root=None)


if __name__ == "__main__":
    unittest.main()
