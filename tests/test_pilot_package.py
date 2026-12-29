"""Synthetic private pilot package loading; no provider or network call."""
import json
import os
import tempfile
import unittest
from pathlib import Path

import test_pilot_journal as journal_fixtures
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_package import PilotPackageError, load_pilot_approval_package


class PilotPackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-package-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "package"
        self.root.mkdir(mode=0o700)
        self.plan = journal_fixtures.package()["approved_plan"]
        self.entry = approval_entry_from_plan(
            self.plan, approver="Example Owner", decision="approved",
            decided_at="2026-09-28T06:00:00Z", evidence_refs=["private/before.json"])
        self.plan_file = self.root / "plan.json"
        self.ledger_file = self.root / "ledger.jsonl"
        self._write(self.plan_file, json.dumps(self.plan))
        self._write(self.ledger_file, json.dumps(self.entry.as_dict()) + "\n")

    @staticmethod
    def _write(path, content):
        path.write_text(content, encoding="utf-8")
        path.chmod(0o600)

    def load(self, **changed):
        args = dict(
            root=self.root, plan_file="plan.json", ledger_file="ledger.jsonl",
            expected_plan_hash=plan_hash(self.plan),
            expected_entry_hash=plan_hash(self.entry.as_dict()),
            expected_approver="Example Owner",
        )
        args.update(changed)
        return load_pilot_approval_package(**args)

    def test_exact_package_is_frozen_and_has_no_execution_authority(self):
        package = self.load()
        self.assertEqual(package.plan_hash, plan_hash(self.plan))
        self.assertEqual(package.entry_hash, plan_hash(self.entry.as_dict()))
        self.assertEqual(package.approval_entry().decision, "approved")
        plan = package.plan()
        plan["id"] = "changed"
        self.assertEqual(package.plan()["id"], self.plan["id"])
        self._write(self.plan_file, json.dumps({"id": "changed"}))
        self.assertEqual(package.plan()["id"], self.plan["id"])
        self.assertFalse(hasattr(package, "request"))

    def test_wrong_external_reference_or_approver_fails_closed(self):
        for changed in (
            {"expected_plan_hash": "0" * 64},
            {"expected_entry_hash": "0" * 64},
            {"expected_approver": "another-person"},
        ):
            with self.subTest(changed=changed), self.assertRaises(PilotPackageError):
                self.load(**changed)

    def test_ledger_requires_one_exact_approved_entry(self):
        self._write(self.ledger_file, json.dumps(self.entry.as_dict()) + "\n" +
                    json.dumps(self.entry.as_dict()) + "\n")
        with self.assertRaisesRegex(PilotPackageError, "^package-content-invalid$"):
            self.load()
        rejected = approval_entry_from_plan(
            self.plan, approver="Example Owner", decision="rejected",
            decided_at="2026-09-28T06:00:00Z", evidence_refs=["private/before.json"])
        self._write(self.ledger_file, json.dumps(rejected.as_dict()) + "\n")
        with self.assertRaisesRegex(PilotPackageError, "^package-content-invalid$"):
            self.load(expected_entry_hash=plan_hash(rejected.as_dict()))

    def test_duplicate_json_keys_and_changed_ledger_are_rejected(self):
        self._write(self.plan_file, '{"id":"one","id":"two"}')
        with self.assertRaisesRegex(PilotPackageError, "^package-content-invalid$"):
            self.load()
        self._write(self.plan_file, json.dumps(self.plan))
        row = self.entry.as_dict()
        row["writes_enabled"] = True
        self._write(self.ledger_file, json.dumps(row) + "\n")
        with self.assertRaisesRegex(PilotPackageError, "^package-content-invalid$"):
            self.load()

    def test_symlinks_hardlinks_permissions_and_traversal_are_rejected(self):
        other = Path(self.tmp.name) / "other.json"
        self._write(other, json.dumps(self.plan))
        self.plan_file.unlink()
        self.plan_file.symlink_to(other)
        with self.assertRaisesRegex(PilotPackageError, "^package-file-unsafe$"):
            self.load()
        self.plan_file.unlink()
        os.link(other, self.plan_file)
        with self.assertRaisesRegex(PilotPackageError, "^package-file-unsafe$"):
            self.load()
        self.plan_file.unlink()
        self._write(self.plan_file, json.dumps(self.plan))
        self.plan_file.chmod(0o644)
        with self.assertRaisesRegex(PilotPackageError, "^package-file-unsafe$"):
            self.load()
        with self.assertRaisesRegex(PilotPackageError, "^package-file-unsafe$"):
            self.load(plan_file="../plan.json")
        self.plan_file.chmod(0o600)
        alias = Path(self.tmp.name) / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(PilotPackageError, "^package-root-unsafe$"):
            self.load(root=alias)

    def test_file_size_and_absent_file_fail_closed(self):
        self._write(self.plan_file, "x" * (1_048_576 + 1))
        with self.assertRaisesRegex(PilotPackageError, "^package-file-unsafe$"):
            self.load()
        self.plan_file.unlink()
        with self.assertRaisesRegex(PilotPackageError, "^package-file-unsafe$"):
            self.load()


if __name__ == "__main__":
    unittest.main()
