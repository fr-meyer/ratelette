"""Offline private framing/FD proof; production starter never executes."""
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ratelette.pilot_journal import PilotExecutionHandle
from ratelette.pilot_runner import GuardedPilotResult
from ratelette.pilot_sequence import PilotSequenceAssessment
from ratelette.pilot_native_effect_worker import _fixed_bytes, serve_native_effect_worker, START_SCHEMA


class NativeEffectWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.roots = {}
        for index, role in enumerate(("approvals", "journal", "archive")):
            path = Path(self.tmp.name)/role
            path.mkdir(mode=0o700)
            (path/".lock").touch(mode=0o600)
            directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            lock = os.open(path/".lock", os.O_RDWR)
            self.addCleanup(os.close, directory)
            self.addCleanup(os.close, lock)
            self.roots[role] = (path, directory, lock)
        self.output = io.StringIO()
        self.frame = {"schema_version":START_SCHEMA,"kind":"invoke","attempt_id":"a"*32,"payload":{}}

    def serve(self, frame, binder):
        return serve_native_effect_worker(configuration={"operator":"fixed"}, input_pipe=io.StringIO(frame),
            output_pipe=self.output, bind_handler=binder, inherited_roots=self.roots)

    def test_native_handler_cannot_be_activated_by_an_operator_argument(self):
        from ratelette.pilot_live_approval import PilotWhatsAppRoute
        from ratelette.pilot_native_ingress import bind_native_pilot_handler

        with self.assertRaisesRegex(ValueError, "^native-pilot-runtime-disabled$"):
            bind_native_pilot_handler(
                route=PilotWhatsAppRoute("test", "agent", "+12025550100", "+12025550101"),
                runtime_enabled=True, current_native_authority=lambda: True,
            )

    def test_operator_entrypoint_cannot_be_enabled_by_input_or_environment(self):
        from ratelette.pilot_native_effect_worker import serve_operator_bound_worker
        with patch.dict(os.environ, {"NATIVE_PILOT_RUNTIME_ENABLED": "1"}), patch(
            "ratelette.pilot_native_effect_worker._fixed_bytes",
            side_effect=AssertionError("disabled worker must not read private descriptors"),
        ):
            self.assertFalse(serve_operator_bound_worker("a" * 64))

    @staticmethod
    def result():
        return GuardedPilotResult(
            packet_hash="1"*64, approval_hash="2"*64,
            handle=PilotExecutionHandle("fixture", "3"*64, "4"*64),
            sequence=PilotSequenceAssessment("manual-review", "not-sent", "not-sent"),
        )

    def test_non_result_or_unsafe_review_flag_cannot_report_a_completed_attempt(self):
        async def delayed():
            return self.result()

        for result in (None, False, True, {"manual_review_required": True}, delayed(),
                       replace(self.result(), manual_review_required=False),
                       replace(self.result(), manual_review_required=1)):
            with self.subTest(value=type(result).__name__):
                self.output = io.StringIO()
                self.assertFalse(self.serve(json.dumps(self.frame)+"\n", lambda *_: lambda _: result))
                self.assertEqual(json.loads(self.output.getvalue())["outcome"], "blocked-or-unresolved")

    def test_completed_fake_handler_does_not_unlock_or_close_inherited_descriptions(self):
        def bind(configuration, effects):
            self.assertEqual(configuration, {"operator":"fixed"})
            def handle(payload):
                self.assertEqual(payload, {})
                return self.result()
            return handle
        with patch("ratelette.pilot_native_effects.os.close", side_effect=os.close) as closing:
            self.assertTrue(self.serve(json.dumps(self.frame)+"\n", bind))
            owned = {fd for _,directory,lock in self.roots.values() for fd in (directory,lock)}
            self.assertFalse(owned.intersection(call.args[0] for call in closing.call_args_list))
        for _,directory,lock in self.roots.values():
            os.fstat(directory); os.fstat(lock)
        self.assertEqual(json.loads(self.output.getvalue())["outcome"], "manual-review-required")

    def test_private_failure_emits_only_safe_outcome_and_retains_descriptors(self):
        def bind(_configuration, _effects):
            raise RuntimeError("PRIVATE-secret-provider-body")
        self.assertFalse(self.serve(json.dumps(self.frame)+"\n", bind))
        self.assertNotIn("PRIVATE", self.output.getvalue())
        self.assertEqual(json.loads(self.output.getvalue())["outcome"], "blocked-or-unresolved")

    def test_malformed_duplicate_oversize_or_selector_frames_never_bind(self):
        def forbidden(*_):
            self.fail("invalid invoke reached private binding")
        frames = [json.dumps(self.frame), '{"kind":"invoke","kind":"invoke"}\n', "x"*8193+"\n",
                  json.dumps({**self.frame,"roots":["caller"]})+"\n",
                  json.dumps({**self.frame,"attempt_id":"invalid"})+"\n"]
        for frame in frames:
            self.output = io.StringIO()
            self.assertFalse(self.serve(frame, forbidden))
            self.assertEqual(self.output.getvalue(), "")

    def test_pinned_inherited_input_refuses_hash_permission_or_identity_changes(self):
        path = Path(self.tmp.name)/"fixed.json"
        path.write_bytes(b'{"synthetic":true}')
        path.chmod(0o600)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        self.addCleanup(os.close, fd)
        pin = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(_fixed_bytes(fd, pin), path.read_bytes())
        with self.assertRaises(ValueError):
            _fixed_bytes(fd, "0"*64)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            _fixed_bytes(fd, pin)
        path.chmod(0o600)
        os.link(path, Path(self.tmp.name)/"alias")
        with self.assertRaises(ValueError):
            _fixed_bytes(fd, pin)


if __name__ == "__main__":
    unittest.main()
