"""Offline delegated-effect framing and shared-open-description proof."""
import base64
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ratelette.pilot_journal import PilotExecutionJournal
from ratelette.pilot_native_effects import NativePilotEffects, PilotNativeEffectError, SCHEMA


class PilotNativeEffectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.roots, self.descriptors = {}, []
        for role in ("approvals", "journal", "archive"):
            path = self.root/role
            PilotExecutionJournal(path)
            root_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            lock_fd = os.open(path/".lock", os.O_RDWR | os.O_NOFOLLOW)
            self.descriptors += [root_fd, lock_fd]
            self.roots[role] = (path, root_fd, lock_fd)
        self.addCleanup(self.close_descriptors)
        self.output = io.StringIO()

    def close_descriptors(self):
        while self.descriptors:
            os.close(self.descriptors.pop())

    def client(self, replies):
        return NativePilotEffects(input_pipe=io.StringIO(replies), output_pipe=self.output,
                                  attempt_id="a"*32, inherited_roots=self.roots)

    def reply(self, sequence, status=None, **changed):
        return json.dumps(dict(schema_version=SCHEMA, kind="effect-result", attempt_id="a"*32,
            sequence=sequence, status="committed", http_status=status, **changed)) + "\n"

    def test_journal_writes_are_proposals_only(self):
        client = self.client(self.reply(1))
        journal = PilotExecutionJournal(self.root/"approvals", native_effects=client)
        with journal._locked() as fd:
            journal._write_new(fd, "approval_synthetic.json", {"effect":"synthetic"})
        self.assertFalse((self.root/"approvals"/"approval_synthetic.json").exists())
        frame = json.loads(self.output.getvalue())
        self.assertEqual(frame["operation"], "write-new")
        self.assertEqual(frame["role"], "approvals")
        self.assertEqual(json.loads(base64.b64decode(frame["data"])), {"effect":"synthetic"})

    def test_completed_post_fact_is_not_local_http(self):
        client = self.client(self.reply(1, 200))
        self.assertEqual(client.post("POST", "/v1/listings/demo/overrides", {}, 30), (200, None))
        frame = json.loads(self.output.getvalue())
        self.assertEqual(frame["operation"], "post")
        self.assertNotIn("headers", frame)

    def test_prior_observation_cannot_make_failed_write_happen_locally(self):
        client = self.client(self.reply(1) + '{}\n')
        self.assertTrue(client.observe_owner())
        with self.assertRaises(PilotNativeEffectError):
            client.write_new(self.root/"approvals", "approval_synthetic.json", b'{}')
        self.assertFalse((self.root/"approvals"/"approval_synthetic.json").exists())
        with self.assertRaises(PilotNativeEffectError): client.observe_owner()

    def test_wrong_or_duplicate_reply_closes_session(self):
        for reply in (self.reply(2), self.reply(1).replace('"sequence": 1', '"sequence": 1, "sequence": 1'),
                      self.reply(1).replace('"http_status": null', '"http_status": NaN'), ''):
            client = self.client(reply)
            with self.assertRaises(PilotNativeEffectError): client.observe_owner()
            with self.assertRaises(PilotNativeEffectError): client.observe_owner()

    def test_missing_lock_is_not_recreated_in_native_mode(self):
        client = self.client("")
        path = self.root/"approvals"/".lock"
        path.unlink()
        with self.assertRaises(ValueError): PilotExecutionJournal(self.root/"approvals", native_effects=client)
        self.assertFalse(path.exists())

    def test_permission_revocation_is_rechecked(self):
        client = self.client("")
        path, root_fd, lock_fd = self.roots["approvals"]
        os.chmod(path/".lock", 0o644)
        with self.assertRaises(PilotNativeEffectError): client.assert_root(path, root_fd, lock_fd)

    def test_duplicate_and_boolean_descriptors_refuse(self):
        original = self.roots["approvals"]
        for changed in ((original[0], True, original[2]), (original[0], original[1], original[1])):
            self.roots["approvals"] = changed
            with self.assertRaises(PilotNativeEffectError): self.client("")
        self.roots["approvals"] = original

    def test_close_does_not_unlock_shared_open_description(self):
        client = self.client("")
        client.close()
        fd = os.open(self.root/"approvals"/".lock", os.O_RDWR)
        try:
            with self.assertRaises(BlockingIOError): fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally: os.close(fd)

    def test_borrowed_journal_closing_fresh_descriptors_keeps_mutex(self):
        client = self.client("")
        journal = PilotExecutionJournal(self.root/"approvals", native_effects=client)
        with journal._locked():
            pass
        fd = os.open(self.root/"approvals"/".lock", os.O_RDWR)
        try:
            with self.assertRaises(BlockingIOError): fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally: os.close(fd)

    def test_real_child_exit_keeps_parent_description_locked(self):
        fd = self.roots["approvals"][2]
        code = "import fcntl,sys;fcntl.flock(int(sys.argv[1]),fcntl.LOCK_EX|fcntl.LOCK_NB)"
        result = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code, str(fd)],
                                pass_fds=(fd,), capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        probe = os.open(self.root/"approvals"/".lock", os.O_RDWR)
        try:
            with self.assertRaises(BlockingIOError): fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.close(fd)
            self.descriptors.remove(fd)
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally: os.close(probe)

    def test_runner_cannot_fall_back_to_python_http_with_native_stores(self):
        from test_pilot_runner import PilotRunnerTests
        from ratelette.pilot_live_approval import PilotLiveApprovalStore
        fixture = PilotRunnerTests(methodName="runTest")
        fixture.setUp()
        try:
            client = self.client("")
            fixture.approvals = PilotLiveApprovalStore(self.root/"approvals", native_effects=client)
            with self.assertRaisesRegex(ValueError, "pilot-native-effect-context-blocked"):
                fixture.run_pilot()
            self.assertEqual(fixture.write_opener.calls, [])
            self.assertEqual(self.output.getvalue(), "")
        finally: fixture.doCleanups()


if __name__ == "__main__":
    unittest.main()
