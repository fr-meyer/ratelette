import copy
import json
import multiprocessing
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import test_pilot_recovery as support
from test_pilot_journal import package
from test_pilot_verification import NOW
from ratelette.pilot_archive import PilotArchiveError, PilotEvidenceArchive, PilotEvidenceHandle
from ratelette.pilot_journal import PilotJournalError


def contender(root, inputs, event, queue):
    try:
        archive = PilotEvidenceArchive(root)
        event.wait(5)
        with patch("ratelette.pilot_verification._verification_now", return_value=NOW), \
             patch("ratelette.pilot_recovery._verification_now", return_value=NOW):
            archive.store_after(**inputs)
        queue.put("stored")
    except PilotArchiveError as exc:
        queue.put(exc.code)


def journal_mutation_contender(journal, handle, queue):
    # Fault injection respects the storage lock but simulates a future mutation
    # of sealed evidence. This is not an exposed journal mutation API.
    try:
        with journal._locked() as root_fd:
            _, _, receipt = journal._records(root_fd, handle)
            receipt.update(outcome="unknown", http_status=None)
            name = "receipt_" + handle.execution_id + ".json"
            fd = os.open(name, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, dir_fd=root_fd)
            with os.fdopen(fd, "w") as stream:
                json.dump(receipt, stream)
                stream.flush()
                os.fsync(stream.fileno())
        queue.put("mutated")
    except PilotJournalError as error:
        queue.put(error.code)


class PilotArchiveTests(unittest.TestCase):
    def setUp(self):
        self.fixture = support.PilotRecoveryTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = Path(self.fixture.tmp.name) / "archive"
        self.archive = PilotEvidenceArchive(self.root)

    def inputs(self):
        data = dict(self.fixture.inputs)
        data["source_snapshots"] = {
            key: {"response": {"synthetic": True}, "provider": key.split("-")[0]}
            for key in ("pricelabs-before", "nowistay-before", "pricelabs-after", "nowistay-after")
        }
        return data

    def save(self, inputs=None, archive=None):
        with patch("ratelette.pilot_verification._verification_now", return_value=NOW), \
             patch("ratelette.pilot_recovery._verification_now", return_value=NOW):
            return (archive or self.archive).store_after(**(inputs or self.inputs()))

    def inspect(self, handle, archive=None):
        return (archive or self.archive).inspect(journal=self.fixture.inputs["journal"], handle=handle)

    def packet_path(self):
        return self.root / ("archive_" + self.fixture.inputs["handle"].execution_id + ".json")

    def test_packet_survives_restart_with_private_permissions_and_all_source_hashes(self):
        handle = self.save()
        packet = self.inspect(handle, PilotEvidenceArchive(self.root))
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.packet_path().stat().st_mode & 0o777, 0o600)
        self.assertEqual(packet["execution_id"], handle.execution_id)
        self.assertEqual(len(packet["snapshot_hashes"]), 10)
        self.assertNotIn("source_snapshots", packet)
        self.assertEqual(
            set(packet["nowistay_sources"]),
            {"before", "after"},
        )
        self.assertEqual(packet["journal_records"], self.fixture.inputs["journal"].inspect(self.fixture.inputs["handle"]))
        self.assertEqual(packet["verification"]["blocking_codes"], ["downstream-price-mismatch"])
        self.assertEqual(packet["recovery"]["status"], "recovery-review-needed")
        for key in ("writes_enabled", "provider_writes_enabled", "rollback_authorized",
                    "automatic_rollback_allowed", "automatic_retry_allowed",
                    "live_pilot_complete", "automation_ready", "source_authentication_proven"):
            self.assertFalse(packet[key])

    def test_supplied_controls_are_archived_as_blocked_evidence_without_recovery_candidate(self):
        self.fixture.inputs["override_after"]["overrides"][0]["min_stay"] = 3
        packet = self.inspect(self.save())
        self.assertEqual(packet["verification"]["blocking_codes"], ["pricelabs-overrides-invalid"])
        self.assertEqual(packet["recovery"]["status"], "investigation-required")
        self.assertIsNone(packet["recovery"]["review_candidate"])

    def test_source_and_normalized_inputs_are_frozen_before_storage(self):
        inputs = self.inputs()
        handle = self.save(inputs)
        before = self.inspect(handle)
        inputs["nowistay_after"]["items"][0]["price"] = "999"
        inputs["source_snapshots"]["pricelabs-after"]["response"]["synthetic"] = False
        self.assertEqual(self.inspect(handle), before)
        self.assertNotIn("source_snapshots", before)
        before["normalized_snapshots"]["nowistay_after"]["items"][0]["price"] = "1"
        self.assertNotEqual(self.inspect(handle), before)

    def test_directory_enumeration_failure_has_only_safe_error_category(self):
        with patch("ratelette.pilot_archive.os.listdir",
                   side_effect=OSError("PRIVATE_PROVIDER_FILESYSTEM_DETAIL")):
            with self.assertRaisesRegex(PilotArchiveError, "^storage-error$") as error:
                self.save()
        self.assertEqual(error.exception.code, "storage-error")
        self.assertNotIn("PRIVATE_PROVIDER", str(error.exception))
        self.assertFalse(self.packet_path().exists())

    def test_full_approved_plan_mismatch_creates_no_archive_record(self):
        inputs = self.inputs()
        inputs["approved_plan"] = copy.deepcopy(inputs["approved_plan"])
        inputs["approved_plan"]["id"] = "other"
        with self.assertRaisesRegex(PilotArchiveError, "approved-plan-mismatch"):
            self.save(inputs)
        self.assertFalse(self.packet_path().exists())

    def test_replay_is_blocked_after_reopening_archive(self):
        self.save()
        with self.assertRaisesRegex(PilotArchiveError, "archive-already-consumed"):
            self.save(archive=PilotEvidenceArchive(self.root))

    def test_same_approved_plan_with_another_execution_id_is_blocked(self):
        self.save()
        def alternate_package():
            return package(execution_id="pilot-second")
        with patch("test_pilot_recovery.package", side_effect=alternate_package):
            self.fixture.reserve()
        with self.assertRaisesRegex(PilotArchiveError, "archive-already-consumed"):
            self.save()
        self.assertFalse((self.root / "archive_pilot-second.json").exists())

    def test_unknown_and_rejected_receipts_remain_investigation_without_retry(self):
        for phase in ("unknown", "rejected", "not-sent"):
            with self.subTest(phase=phase):
                self.fixture.reserve(phase)
                other = PilotEvidenceArchive(Path(self.fixture.tmp.name) / ("archive-" + phase))
                packet = self.inspect(self.save(archive=other), other)
                self.assertEqual(packet["journal_records"]["phase"], phase)
                self.assertEqual(packet["verification"]["blocking_codes"], ["transport-unresolved"])
                self.assertIsNone(packet["recovery"]["review_candidate"])
                self.assertFalse(packet["automatic_retry_allowed"])

    def test_missing_receipt_cannot_create_final_after_packet(self):
        for phase in ("reserved", "interrupted"):
            self.fixture.reserve(phase)
            with self.assertRaisesRegex(PilotArchiveError, "journal-receipt-unsealed"):
                self.save()
            self.assertFalse(self.packet_path().exists())

    def test_archive_root_must_be_separate_from_execution_journal(self):
        same = PilotEvidenceArchive(self.fixture.inputs["journal"].root)
        with self.assertRaisesRegex(PilotArchiveError, "archive-root-is-journal"):
            self.save(archive=same)

    def test_wrong_handle_and_changed_journal_binding_are_rejected(self):
        handle = self.save()
        for bad in (replace(handle, record_hash="0" * 64), replace(handle, execution_id="../outside"),
                    replace(handle, plan_hash="broken"), object()):
            with self.subTest(handle=type(bad).__name__), self.assertRaises(PilotArchiveError):
                self.inspect(bad)
        self.fixture.reserve()
        with self.assertRaises(PilotArchiveError):
            self.inspect(handle)

    def test_credential_keys_nonfinite_and_oversized_json_are_refused_without_secret_output(self):
        for key, value in (("Authorization", "PRIVATE_PROVIDER_DETAIL"), ("Client-Secret", None),
                           ("nested", {"refresh_token": "PRIVATE_PROVIDER_DETAIL"}),
                           ("price", float("nan")), ("large", "x" * 1_100_000)):
            inputs = self.inputs()
            inputs["source_snapshots"]["pricelabs-after"]["response"][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(PilotArchiveError, "^invalid-evidence$"):
                self.save(inputs)
            self.assertFalse(self.packet_path().exists())

    def test_common_and_prefixed_credentials_are_refused_but_counts_remain_metadata(self):
        keys = ("token", "secret", "access_key", "session_token", "id_token",
                "X-Auth-Token", "BearerToken", "aws_secret_access_key",
                "Database-Password", "Signing_Private_Key", "WebhookSecret",
                "SecretKey", "AccessKeyId", "Api-Key-ID", "SessionKey",
                "Proxy-Authorization", "Authorization-Header", "Authentication",
                "Bearer", "JWT", "JWT-Key", "Cookie-Header", "session_cookie",
                "passwd", "pwd", "PasswordHash")
        for key in keys:
            inputs = self.inputs()
            inputs["source_snapshots"]["pricelabs-after"]["response"]["details"] = [
                {key: "PRIVATE_PROVIDER_CREDENTIAL_DETAIL"}]
            with self.subTest(key=key):
                with self.assertRaisesRegex(PilotArchiveError, "^invalid-evidence$"):
                    self.save(inputs)
                self.assertFalse(self.packet_path().exists())
        inputs = self.inputs()
        inputs["source_snapshots"]["pricelabs-after"]["response"].update(
            token_count=2, secret_version=3, property_key="synthetic-property")
        packet = self.inspect(self.save(inputs))
        self.assertNotIn("source_snapshots", packet)
        self.assertRegex(
            packet["snapshot_hashes"]["source:pricelabs-after"],
            r"^[0-9a-f]{64}$",
        )

    def test_non_string_json_keys_and_overdeep_input_are_refused(self):
        for value in ({1: "first", "1": "other"},):
            inputs = self.inputs();inputs["source_snapshots"]["pricelabs-after"] = value
            with self.assertRaisesRegex(PilotArchiveError, "invalid-evidence"):
                self.save(inputs)
        nested = {}
        for _ in range(60): nested = {"child": nested}
        inputs = self.inputs();inputs["source_snapshots"]["pricelabs-after"] = nested
        with self.assertRaisesRegex(PilotArchiveError, "invalid-evidence"):
            self.save(inputs)

    def test_source_snapshots_require_all_four_nonempty_provider_bodies(self):
        for sources in ({}, {"pricelabs-after": {"synthetic": True}},
                        {**self.inputs()["source_snapshots"], "unrelated": []},
                        {**self.inputs()["source_snapshots"], "pricelabs-after": {}},
                        {**self.inputs()["source_snapshots"], "pricelabs-after": "untrusted"}):
            inputs = self.inputs();inputs["source_snapshots"] = sources
            with self.assertRaisesRegex(PilotArchiveError, "source-snapshots-incomplete"):
                self.save(inputs)

    def test_symlink_root_and_parent_permission_drift_are_blocked(self):
        alias = self.root.parent / "alias";alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(PilotArchiveError): PilotEvidenceArchive(alias)
        self.root.parent.chmod(0o777)
        try:
            with self.assertRaisesRegex(PilotArchiveError, "journal-unresolved"): self.save()
        finally:
            self.root.parent.chmod(0o700)
        self.assertFalse(self.packet_path().exists())

    def test_root_replacement_is_detected_before_any_archive_write(self):
        moved = self.root.parent / "old-archive"
        self.root.rename(moved);self.root.mkdir(mode=0o700)
        with self.assertRaisesRegex(PilotArchiveError, "unsafe-root"): self.save()
        self.assertFalse(self.packet_path().exists())

    def test_record_tampering_cannot_pass_digest_or_handle_binding(self):
        handle = self.save()
        path = self.packet_path();envelope = json.loads(path.read_text())
        envelope["record"]["normalized_snapshots"]["nowistay_after"]["items"][0]["price"] = "999"
        path.write_text(json.dumps(envelope))
        with self.assertRaisesRegex(PilotArchiveError, "archive-integrity-invalid"):
            self.inspect(handle)

    def test_hardlinks_symlinks_and_shared_record_permissions_are_refused(self):
        for kind in ("hardlink", "symlink", "shared"):
            root = Path(self.fixture.tmp.name) / ("archive-" + kind)
            archive = PilotEvidenceArchive(root)
            handle = self.save(archive=archive)
            path = root / self.packet_path().name
            extra = root / "extra"
            if kind == "hardlink": os.link(path, extra)
            elif kind == "symlink":
                path.rename(extra);path.symlink_to(extra)
            else: path.chmod(0o644)
            with self.subTest(kind=kind), self.assertRaises(PilotArchiveError):
                self.inspect(handle, archive)

    def test_failed_fsync_keeps_identifier_consumed_and_never_retries(self):
        with patch("ratelette.pilot_journal.os.fsync", side_effect=OSError("private path not shown")):
            with self.assertRaisesRegex(PilotArchiveError, "^storage-error$"): self.save()
        self.assertTrue(self.packet_path().exists())
        with self.assertRaisesRegex(PilotArchiveError, "archive-already-consumed"): self.save()

    def test_partial_record_blocks_replay_and_other_plan_inspection(self):
        path = self.packet_path();path.write_text("{");path.chmod(0o600)
        with self.assertRaisesRegex(PilotArchiveError, "archive-integrity-invalid"): self.save()
        self.assertEqual(path.read_text(), "{")

    def test_concurrent_writers_store_at_most_one_packet(self):
        context = multiprocessing.get_context("fork")
        event, queue = context.Event(), context.Queue()
        processes = [context.Process(target=contender, args=(self.root, self.inputs(), event, queue)) for _ in range(2)]
        for process in processes: process.start()
        self.addCleanup(queue.close)
        event.set()
        results = [queue.get(timeout=10) for _ in processes]
        for process in processes:
            process.join(10)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(results.count("stored"), 1)
        self.assertIn(next(value for value in results if value != "stored"),
                      ("journal-busy", "archive-already-consumed"))
        self.assertEqual(len(list(self.root.glob("archive_*.json"))), 1)

    def test_journal_changed_before_final_transaction_creates_no_packet(self):
        context = multiprocessing.get_context("fork")
        queue = context.Queue()
        self.addCleanup(queue.close)
        original_listdir = os.listdir

        def mutate_before_transaction(root_fd):
            names = original_listdir(root_fd)
            journal_mutation_contender(self.fixture.inputs["journal"],
                                       self.fixture.inputs["handle"], queue)
            self.assertEqual(queue.get(timeout=5), "mutated")
            return names

        with patch("ratelette.pilot_archive.os.listdir", side_effect=mutate_before_transaction):
            with self.assertRaisesRegex(PilotArchiveError, "^journal-binding-mismatch$"):
                self.save()
        self.assertFalse(self.packet_path().exists())

    def test_concurrent_journal_mutation_cannot_run_during_archive_commit(self):
        context = multiprocessing.get_context("fork")
        queue = context.Queue()
        self.addCleanup(queue.close)
        observed = []
        original_write = self.archive._storage._write_new

        def contested_write(root_fd, name, envelope):
            process = context.Process(target=journal_mutation_contender, args=(
                self.fixture.inputs["journal"], self.fixture.inputs["handle"], queue))
            process.start()
            try:
                observed.append(queue.get(timeout=10))
                process.join(10)
                self.assertEqual(process.exitcode, 0)
            finally:
                if process.is_alive():
                    process.terminate()
                    process.join(10)
            original_write(root_fd, name, envelope)

        with patch.object(self.archive._storage, "_write_new", side_effect=contested_write):
            handle = self.save()
        self.assertEqual(observed, ["journal-busy"])
        packet = self.inspect(handle)
        self.assertEqual(packet["journal_records"]["phase"], "accepted-unverified")
        self.assertEqual(packet["journal_records"],
                         self.fixture.inputs["journal"].inspect(self.fixture.inputs["handle"]))

    def test_archive_capacity_requires_a_separate_reviewed_retention_decision(self):
        self.save()
        with patch("ratelette.pilot_archive.MAX_ARCHIVE_RECORDS", 1):
            with self.assertRaisesRegex(PilotArchiveError, "archive-capacity-reached"): self.save()


    def test_copying_packet_to_another_archive_root_does_not_preserve_binding(self):
        handle = self.save()
        copied = PilotEvidenceArchive(Path(self.fixture.tmp.name) / "copied-archive")
        target = copied.root / self.packet_path().name
        target.write_bytes(self.packet_path().read_bytes());target.chmod(0o600)
        with self.assertRaisesRegex(PilotArchiveError, "archive-integrity-invalid"):
            self.inspect(handle, copied)


    def test_deeply_corrupted_archive_json_uses_a_safe_error_category(self):
        handle = self.save()
        self.packet_path().write_text('{"record":' + "[" * 2000 + "0" + "]" * 2000 + "}")
        with self.assertRaisesRegex(PilotArchiveError, "^archive-integrity-invalid$"):
            self.inspect(handle)


    def test_sealed_handle_can_be_rediscovered_after_restart_without_writes(self):
        handle = self.save()
        execution = self.fixture.inputs["handle"]
        journal = self.fixture.inputs["journal"]
        reopened = PilotEvidenceArchive(self.root)
        before = journal.inspect(execution)
        recovered = reopened.find_sealed_handle(journal=journal, execution=execution)
        self.assertEqual(recovered, handle)
        packet = reopened.inspect(journal=journal, handle=recovered)
        self.assertEqual(packet["execution_id"], execution.execution_id)
        self.assertEqual(packet["journal_records"], before)
        self.assertEqual(journal.inspect(execution), before)
        self.assertFalse(before["automatic_retry_allowed"])

    def test_absent_archive_is_not_a_retry_signal(self):
        execution = self.fixture.inputs["handle"]
        journal = self.fixture.inputs["journal"]
        self.assertIsNone(self.archive.find_sealed_handle(
            journal=journal, execution=execution))
        self.assertFalse(journal.inspect(execution)["automatic_retry_allowed"])

    def test_partial_archive_blocks_recovery_lookup(self):
        execution = self.fixture.inputs["handle"]
        journal = self.fixture.inputs["journal"]
        self.packet_path().write_text('{"record":')
        self.packet_path().chmod(0o600)
        with self.assertRaises(PilotArchiveError) as raised:
            PilotEvidenceArchive(self.root).find_sealed_handle(
                journal=journal, execution=execution)
        self.assertNotIn(str(self.root), str(raised.exception))

    def test_copied_archive_cannot_recover_a_foreign_handle(self):
        self.save()
        copied = PilotEvidenceArchive(Path(self.fixture.tmp.name) / "copied-recovery")
        target = copied.root / self.packet_path().name
        target.write_bytes(self.packet_path().read_bytes())
        target.chmod(0o600)
        with self.assertRaisesRegex(PilotArchiveError, "^archive-integrity-invalid$"):
            copied.find_sealed_handle(
                journal=self.fixture.inputs["journal"],
                execution=self.fixture.inputs["handle"])


if __name__ == "__main__":
    unittest.main()
