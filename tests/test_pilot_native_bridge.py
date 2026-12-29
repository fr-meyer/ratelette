"""Private worker framing/replay and final-owner refusals, without any I/O."""
import io
import json
import unittest

from ratelette.pilot_native_bridge import SCHEMA, MAX_FRAME_BYTES, serve_native_pilot_worker


class PilotNativeBridgeTests(unittest.TestCase):
    attempt = "a" * 32

    def frame(self, kind, **extra):
        return json.dumps(dict(schema_version=SCHEMA, kind=kind, attempt_id=self.attempt, **extra)) + "\n"

    def run_worker(self, text, *, enabled=True, owner=lambda: True, checks=1):
        effects = []
        bindings = []
        output = io.StringIO()
        def bind(guard):
            bindings.append(True)
            def handle(_):
                for _ in range(checks):
                    guard()
                effects.append(True)
                raise ValueError("PRIVATE_FIXTURE_DETAIL")
            return handle
        completed = serve_native_pilot_worker(
            bind_handler=bind, current_native_authority=owner,
            input_pipe=io.StringIO(text), output_pipe=output, runtime_enabled=enabled)
        self.assertFalse(completed)
        self.assertNotIn("PRIVATE", output.getvalue())
        return effects, bindings, output.getvalue()

    def test_disabled_default_and_missing_final_owner_never_bind(self):
        invoke = self.frame("invoke", payload={})
        for settings in ({"enabled": False}, {"owner": None}):
            with self.subTest(settings=settings):
                effects, bindings, _ = self.run_worker(invoke, **settings)
                self.assertEqual(effects, [])
                self.assertEqual(bindings, [])

    def test_parent_true_requires_current_live_owner_after_pipe_wait(self):
        text = self.frame("invoke", payload={}) + self.frame("authority-response", sequence=1, allowed=True)
        effects, _, _ = self.run_worker(text, owner=lambda: False)
        self.assertEqual(effects, [])
        effects, _, _ = self.run_worker(text)
        self.assertEqual(effects, [True])

    def test_wrong_attempt_sequence_kind_and_nonliteral_allowed_refuse(self):
        replies = [
            dict(sequence=1, allowed=True, attempt_id="b"*32),
            dict(sequence=2, allowed=True), dict(sequence=True, allowed=True),
            dict(sequence=1, allowed=1), dict(sequence=1, allowed="true"),
            dict(sequence=1, allowed=True, kind="invoke"),
            dict(sequence=1, allowed=True, runtime_enabled=True),
        ]
        for changed in replies:
            reply = dict(schema_version=SCHEMA, kind="authority-response", attempt_id=self.attempt,
                         sequence=1, allowed=True)
            reply.update(changed)
            with self.subTest(changed=changed):
                effects, _, _ = self.run_worker(self.frame("invoke", payload={}) + json.dumps(reply)+"\n")
                self.assertEqual(effects, [])

    def test_duplicate_or_oversized_invoke_cannot_reach_binding(self):
        valid = self.frame("invoke", payload={})
        duplicate = valid.rstrip()[:-1] + ',"attempt_id":"'+self.attempt+'"}\n'
        nested = valid.replace('"payload": {}', '"payload": {"from_me": false,"from_me": true}')
        for text in (duplicate, nested, "x" * (MAX_FRAME_BYTES+1) + "\n"):
            effects, bindings, _ = self.run_worker(text)
            self.assertEqual(effects, [])
            self.assertEqual(bindings, [])

    def test_replayed_reply_and_eof_cannot_satisfy_next_owner_check(self):
        reply = self.frame("authority-response", sequence=1, allowed=True)
        for suffix in ("", reply):
            effects, _, _ = self.run_worker(self.frame("invoke", payload={})+reply+suffix, checks=2)
            self.assertEqual(effects, [])

    def test_async_final_checker_is_not_live_authority(self):
        async def asynchronous():
            return True
        text = self.frame("invoke", payload={}) + self.frame("authority-response", sequence=1, allowed=True)
        for owner in (asynchronous, lambda: asynchronous()):
            effects, _, _ = self.run_worker(text, owner=owner)
            self.assertEqual(effects, [])

    def test_message_cannot_select_worker_enablement_or_configuration(self):
        invoke = dict(schema_version=SCHEMA, kind="invoke", attempt_id=self.attempt,
                      payload={}, runtime_enabled=True, packet="caller-choice")
        effects, bindings, _ = self.run_worker(json.dumps(invoke)+"\n")
        self.assertEqual(effects, [])
        self.assertEqual(bindings, [])
