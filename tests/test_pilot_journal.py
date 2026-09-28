import hashlib
import json
import multiprocessing
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_journal import PilotExecutionJournal, PilotExecutionHandle, PilotJournalError
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
    PriceLabsLiveWriteGate,
)


def package(*, execution_id="pilot-1", reason="approved pilot", pms="demo-pms"):
    batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
        listing_id="demo-listing", pms=pms,
        overrides=[PriceLabsClearFinalPriceKeepMinMaxOverride(
            date="2026-11-21", currency="EUR", min_price="130", max_price="305", reason=reason)],
    )
    request = {"method": "POST", "path": batch.path(), "body": batch.as_body()}
    request_hash = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    plan = {"id": "demo-plan", "mode": "review-only", "writes_enabled": False,
            "approval_status": "reviewable", "approval_blockers": [],
            "changes": [{"listing_id": "demo-listing", "stay_date": "2026-11-21",
                         "currency": "EUR", "local_min": "130", "local_max": "305"}],
            "pilot_scope": {"provider": "pricelabs", "listing_id": "demo-listing", "pms": pms,
                            "exact_dates": ["2026-11-21"], "max_dates": 1,
                            "request_hash": request_hash, "after_snapshot_path": "private/after.json"}}
    entry = approval_entry_from_plan(plan, approver="Example Owner", decision="approved",
                                    decided_at="2026-09-27T10:00:00Z", evidence_refs=["private/before.json"])
    gate = PriceLabsLiveWriteGate(
        live_write_approved=True, approved_by="Example Owner", approval_reference="approval-ledger:" + plan_hash(plan),
        approved_at=entry.decided_at, plan_id=plan["id"], plan_hash=plan_hash(plan),
        execution_id=execution_id, after_snapshot_path="private/after.json", exact_dates=batch.dates())
    return {"batch": batch, "gate": gate, "approved_plan": plan, "approval_entry": entry}


def contender(root, values, event, queue):
    try:
        journal = PilotExecutionJournal(root)
        event.wait(5)
        journal.reserve(**values)
        queue.put("reserved")
    except PilotJournalError as exc:
        queue.put(exc.code)


class PilotJournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "journal"
        self.journal = PilotExecutionJournal(self.root)
        self.values = package()

    def reserve(self):
        return self.journal.reserve(**self.values)

    def test_intent_binds_exact_request_and_stays_unverified(self):
        handle = self.reserve()
        result = self.journal.inspect(handle)
        self.assertEqual(result["phase"], "reserved")
        self.assertFalse(result["automatic_retry_allowed"])
        self.assertTrue(result["provider_verification_required"])
        self.assertEqual(result["intent"]["request"]["body"], self.values["batch"].as_body())
        self.assertEqual(self.values["gate"].approval_reference, "approval-ledger:" + self.values["gate"].plan_hash)
        self.assertEqual(result["intent"]["approval_hash"], plan_hash(self.values["approval_entry"].as_dict()))
        self.assertNotIn("price", result["intent"]["request"]["body"]["overrides"][0])
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        for path in self.root.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_duplicate_execution_and_duplicate_plan_block(self):
        self.reserve()
        for values in (self.values, package(execution_id="pilot-2"), package(reason="different-plan")):
            with self.subTest(values=values["gate"].execution_id), self.assertRaises(PilotJournalError):
                self.journal.reserve(**values)
        self.assertFalse((self.root / "execution_pilot-2.json").exists())

    def test_single_use_survives_new_journal_instance(self):
        handle = self.reserve()
        self.journal.start_dispatch(handle)
        reopened = PilotExecutionJournal(self.root)
        self.assertEqual(reopened.inspect(handle)["phase"], "dispatch-unresolved")
        with self.assertRaisesRegex(PilotJournalError, "execution-consumed"):
            reopened.start_dispatch(handle)
        with self.assertRaises(PilotJournalError):
            reopened.reserve(**package(execution_id="retry-id"))

    def test_success_receipt_requires_dispatch_and_remains_unverified(self):
        handle = self.reserve()
        with self.assertRaisesRegex(PilotJournalError, "invalid-receipt"):
            self.journal.record_receipt(handle, outcome="accepted", http_status=200)
        self.journal.start_dispatch(handle)
        self.journal.record_receipt(handle, outcome="accepted", http_status=200)
        self.assertEqual(self.journal.inspect(handle)["phase"], "accepted-unverified")
        with self.assertRaisesRegex(PilotJournalError, "receipt-exists"):
            self.journal.record_receipt(handle, outcome="accepted", http_status=200)

    def test_not_sent_is_terminal_and_cannot_race_with_dispatch(self):
        handle = self.reserve()
        self.journal.record_receipt(handle, outcome="not-sent")
        self.assertEqual(self.journal.inspect(handle)["phase"], "not-sent")
        with self.assertRaisesRegex(PilotJournalError, "execution-consumed"):
            self.journal.start_dispatch(handle)

    def test_no_send_stop_marker_survives_restart_and_blocks_dispatch(self):
        handle = self.reserve()
        self.journal.start_no_send_stop(handle)
        reopened = PilotExecutionJournal(self.root)
        self.assertEqual(reopened.inspect(handle)["phase"], "no-send-unresolved")
        with self.assertRaisesRegex(PilotJournalError, "execution-consumed"):
            reopened.start_dispatch(handle)
        with self.assertRaisesRegex(PilotJournalError, "invalid-receipt"):
            reopened.record_receipt(handle, outcome="accepted", http_status=200)
        reopened.record_receipt(handle, outcome="not-sent")
        self.assertEqual(reopened.inspect(handle)["phase"], "not-sent")
        self.assertEqual(reopened.inspect(handle)["dispatch"]["kind"], "no-send-stop")

    def test_not_sent_refused_after_dispatch(self):
        handle = self.reserve()
        self.journal.start_dispatch(handle)
        with self.assertRaisesRegex(PilotJournalError, "invalid-receipt"):
            self.journal.record_receipt(handle, outcome="not-sent")

    def test_receipts_classify_uncertain_status_conservatively(self):
        for outcome, code, valid in [("accepted", 500, False), ("accepted", True, False),
                                    ("rejected", 408, False), ("rejected", 409, False),
                                    ("rejected", 429, False), ("rejected", 500, False),
                                    ("rejected", 400, True), ("unknown", 500, True),
                                    ("unknown", None, True), ("unknown", "200", False)]:
            with self.subTest(outcome=outcome, code=code):
                journal = PilotExecutionJournal(Path(self.tmp.name) / ("receipt-" + str(code) + outcome))
                handle = journal.reserve(**self.values)
                journal.start_dispatch(handle)
                if valid:
                    journal.record_receipt(handle, outcome=outcome, http_status=code)
                    self.assertEqual(journal.inspect(handle)["phase"], outcome)
                else:
                    with self.assertRaisesRegex(PilotJournalError, "invalid-receipt"):
                        journal.record_receipt(handle, outcome=outcome, http_status=code)

    def test_fsync_failure_preserves_reservation(self):
        with patch("ratelette.pilot_journal.os.fsync", side_effect=OSError("private detail")):
            with self.assertRaisesRegex(PilotJournalError, "storage-error"):
                self.reserve()
        self.assertTrue((self.root / "execution_pilot-1.json").exists())
        with self.assertRaisesRegex(PilotJournalError, "already-reserved"):
            self.reserve()

    def test_failed_dispatch_fsync_preserves_unresolved_marker(self):
        handle = self.reserve()
        with patch("ratelette.pilot_journal.os.fsync", side_effect=OSError("private detail")):
            with self.assertRaisesRegex(PilotJournalError, "storage-error"):
                self.journal.start_dispatch(handle)
        self.assertEqual(self.journal.inspect(handle)["phase"], "dispatch-unresolved")
        with self.assertRaisesRegex(PilotJournalError, "execution-consumed"):
            self.journal.start_dispatch(handle)

    def test_partial_intent_storage_is_never_repaired_or_replayed(self):
        write = self.journal._write_new
        def fail_second(root_fd, name, value):
            if name.startswith("plan_"):
                raise OSError("private detail")
            write(root_fd, name, value)
        with patch.object(self.journal, "_write_new", side_effect=fail_second):
            with self.assertRaisesRegex(PilotJournalError, "storage-error"):
                self.reserve()
        with self.assertRaisesRegex(PilotJournalError, "already-reserved"):
            self.reserve()

        with self.assertRaisesRegex(PilotJournalError, "already-reserved"):
            self.journal.reserve(**package(execution_id="another-id"))

    def test_changed_intent_or_index_refused(self):
        handle = self.reserve()
        path = self.root / ("plan_" + handle.plan_hash + ".json")
        data = json.loads(path.read_text()); data["request"]["body"]["pms"] = "other"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(PilotJournalError, "identity-mismatch"):
            self.journal.start_dispatch(handle)

    def test_invalid_ids_and_handles_cannot_escape_root(self):
        for value in ("../escape", "", "a/b", "é", "a" * 97):
            with self.subTest(value=value), self.assertRaises(PilotJournalError):
                self.journal.reserve(**{**self.values, "gate": replace(self.values["gate"], execution_id=value)})
        with self.assertRaisesRegex(PilotJournalError, "invalid-handle"):
            self.journal.inspect(PilotExecutionHandle("../escape", "a" * 64, "b" * 64))

    def test_scope_payload_and_approval_changes_are_rejected(self):
        gate = self.values["gate"]
        naive = replace(gate)
        object.__setattr__(naive, "approved_at", datetime(2026, 9, 27, 10, 0))
        for modified in (replace(gate, live_write_approved=False), replace(gate, approved_by="other"),
                         replace(gate, approval_reference="approval-ledger:made-up"),
                          replace(gate, approval_reference="approval-ledger:" + plan_hash(self.values["approval_entry"].as_dict())),
                         replace(gate, after_snapshot_path="elsewhere.json"),
                         naive):
            with self.subTest(gate=modified), self.assertRaisesRegex(PilotJournalError, "invalid-intent"):
                self.journal.reserve(**{**self.values, "gate": modified})
        changed = package(pms="other")["batch"]
        with self.assertRaisesRegex(PilotJournalError, "invalid-intent"):
            self.journal.reserve(**{**self.values, "batch": changed})
        rejected = replace(self.values["approval_entry"], decision="rejected")
        with self.assertRaisesRegex(PilotJournalError, "invalid-intent"):
            self.journal.reserve(**{**self.values, "approval_entry": rejected})
        self.assertEqual(list(self.root.iterdir()), [self.root / ".lock"])

    def test_multiple_dates_refused_before_reservation(self):
        batch = self.values["batch"]
        second = PriceLabsClearFinalPriceKeepMinMaxOverride(date="2026-11-22", currency="EUR",
                   min_price="130", max_price="305", reason="demo")
        with self.assertRaisesRegex(PilotJournalError, "invalid-intent"):
            self.journal.reserve(**{**self.values, "batch": replace(batch, overrides=[batch.overrides[0], second])})

    def test_symlinks_and_permissive_paths_refused(self):
        linked = Path(self.tmp.name) / "linked"
        linked.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(PilotJournalError):
            PilotExecutionJournal(linked)
        os.chmod(self.root, 0o755)
        with self.assertRaisesRegex(PilotJournalError, "unsafe-root"):
            self.reserve()
        os.chmod(self.root, 0o700)
        handle = self.reserve()
        path = self.root / ("plan_" + handle.plan_hash + ".json")
        os.chmod(path, 0o644)
        with self.assertRaisesRegex(PilotJournalError, "unsafe-record"):
            self.journal.inspect(handle)

    def test_cross_process_competing_reservations_allow_at_most_one(self):
        ctx = multiprocessing.get_context("fork")
        event, queue = ctx.Event(), ctx.Queue()
        processes = [ctx.Process(target=contender, args=(self.root, self.values, event, queue)) for _ in range(4)]
        for process in processes:
            process.start()
        event.set()
        results = [queue.get(timeout=10) for _ in processes]
        for process in processes:
            process.join(timeout=10)
            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(results.count("reserved"), 1)
        self.assertTrue(set(results) <= {"reserved", "journal-busy", "already-reserved"})

    def test_journal_lock_prevents_dispatch_receipt_race(self):
        import fcntl
        handle = self.reserve()
        with (self.root / ".lock").open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for operation in (lambda: self.journal.start_dispatch(handle),
                              lambda: self.journal.record_receipt(handle, outcome="not-sent")):
                with self.assertRaisesRegex(PilotJournalError, "journal-busy"):
                    operation()
        self.assertEqual(self.journal.inspect(handle)["phase"], "reserved")

    def test_writable_parent_is_rejected_before_creating_journal(self):
        parent = Path(self.tmp.name) / "shared-parent"
        parent.mkdir(mode=0o700)
        for mode in (0o770, 0o777):
            os.chmod(parent, mode)
            with self.subTest(mode=mode), self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
                PilotExecutionJournal(parent / "new-journal")
            self.assertFalse((parent / "new-journal").exists())
        os.chmod(parent, 0o700)

    def test_writable_intermediate_ancestor_is_rejected(self):
        ancestor = Path(self.tmp.name) / "shared-ancestor"
        parent = ancestor / "private-parent"
        ancestor.mkdir(mode=0o700); parent.mkdir(mode=0o700)
        os.chmod(ancestor, 0o777)
        with self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
            PilotExecutionJournal(parent / "new-journal")
        self.assertFalse((parent / "new-journal").exists())
        os.chmod(ancestor, 0o700)

    def test_intermediate_symlink_is_rejected_without_creating_in_target(self):
        real = Path(self.tmp.name) / "real"
        real.mkdir(mode=0o700); (real / "private").mkdir(mode=0o700)
        link = Path(self.tmp.name) / "intermediate-link"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
            PilotExecutionJournal(link / "private" / "new-journal")
        self.assertFalse((real / "private" / "new-journal").exists())

    def test_live_root_replacement_does_not_free_existing_reservations(self):
        handle = self.reserve()
        preserved = self.root.with_name("preserved-journal")
        self.root.rename(preserved); self.root.mkdir(mode=0o700)
        for operation in (self.reserve, lambda: self.journal.start_dispatch(handle),
                          lambda: self.journal.inspect(handle)):
            with self.assertRaisesRegex(PilotJournalError, "unsafe-root"):
                operation()
        self.assertTrue((preserved / "execution_pilot-1.json").exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_live_parent_replacement_is_rejected_and_original_records_remain(self):
        parent = Path(self.tmp.name) / "trusted-parent"
        parent.mkdir(mode=0o700)
        journal = PilotExecutionJournal(parent / "journal")
        handle = journal.reserve(**self.values)
        preserved = parent.with_name("preserved-parent")
        parent.rename(preserved); parent.mkdir(mode=0o700)
        for operation in (lambda: journal.reserve(**self.values), lambda: journal.start_dispatch(handle),
                          lambda: journal.inspect(handle)):
            with self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
                operation()
        self.assertTrue((preserved / "journal" / "execution_pilot-1.json").exists())
        self.assertEqual(list(parent.iterdir()), [])

    def test_parent_permissions_are_revalidated_before_each_transition(self):
        parent = Path(self.tmp.name) / "trusted-parent"
        parent.mkdir(mode=0o700)
        journal = PilotExecutionJournal(parent / "journal")
        handle = journal.reserve(**self.values)
        os.chmod(parent, 0o777)
        with self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
            journal.start_dispatch(handle)
        with self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
            journal.reserve(**package(execution_id="another-id"))
        self.assertFalse((parent / "journal" / "dispatch_pilot-1.json").exists())
        os.chmod(parent, 0o700)
        self.assertEqual(journal.inspect(handle)["phase"], "reserved")

    def test_parent_traversal_segments_are_rejected(self):
        with self.assertRaisesRegex(PilotJournalError, "unsafe-root"):
            PilotExecutionJournal(Path(self.tmp.name) / "missing" / ".." / "new-journal")
        self.assertFalse((Path(self.tmp.name) / "new-journal").exists())

    def test_rejected_parent_paths_do_not_leak_descriptors(self):
        proc = Path("/proc/self/fd")
        if not proc.exists(): self.skipTest("Linux descriptor inventory unavailable")
        real = Path(self.tmp.name) / "real"
        real.mkdir(mode=0o700)
        link = Path(self.tmp.name) / "link"
        link.symlink_to(real, target_is_directory=True)
        before = len(list(proc.iterdir()))
        for _ in range(25):
            with self.assertRaisesRegex(PilotJournalError, "unsafe-parent"):
                PilotExecutionJournal(link / "new-journal")
        self.assertEqual(len(list(proc.iterdir())), before)
