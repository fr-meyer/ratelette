"""Test-only wrapper around the real operator worker and guarded native handler.

Only this fixture injects fake openers and in-memory synthetic package loaders.
No production entrypoint accepts these replacements or a transport selector.
"""
import base64
from contextlib import ExitStack
import json
from pathlib import Path
import sys
from unittest.mock import patch

from test_pilot_runner import PilotRunnerTests
from test_pilot_collection import NowistayOpener
from ratelette.connectors.nowistay import NowistayClient


def prepare():
    fixture = PilotRunnerTests(methodName="runTest")
    fixture.setUp()
    try:
        packet = fixture.packet.as_dict()
        message = fixture.message
        print(json.dumps({"packet": base64.b64encode(fixture.packet._data).decode(),
            "body": base64.b64encode(json.dumps(packet["request"]["body"], sort_keys=True,
                separators=(",", ":")).encode()).decode(),
            "route": dict(fixture.route.__dict__), "scope": packet["scope"],
            "message_id": message.message_id, "text": message.text,
            "sent_at_ms": int(message.sent_at.timestamp()*1000),
            "received_at_ms": int(message.received_at.timestamp()*1000),
            "now_ms": int(fixture.clock_mock.return_value.timestamp()*1000)}))
    finally:
        fixture.doCleanups()


def serve_fixture(expected_hash, report_path):
    from ratelette.pilot_native_effect_worker import serve_operator_bound_worker
    fixture = PilotRunnerTests(methodName="runTest")
    fixture.setUp()
    opener = NowistayOpener()
    fixture.read_opener.calls.clear()
    constructor_calls = []
    def client(*args, **kwargs):
        constructor_calls.append(True)
        return NowistayClient(*args, **kwargs, opener=opener)
    try:
        with ExitStack() as stack:
            stack.enter_context(patch("ratelette.pilot_native_effect_worker.NowistayClient", side_effect=client))
            stack.enter_context(patch("ratelette.pilot_package.load_pilot_approval_package", return_value=fixture.package))
            stack.enter_context(patch("ratelette.pilot_safety_reader.load_private_pilot_safety_report", return_value=fixture.private.safety))
            stack.enter_context(patch("ratelette.pilot_evidence_reader.load_private_pilot_evidence_bundle", return_value=fixture.private.evidence))
            stack.enter_context(patch("ratelette.pilot_journal.os.write", side_effect=AssertionError("Python writes forbidden")))
            stack.enter_context(patch("ratelette.pilot_runner._build_pilot_write_opener", side_effect=AssertionError("Python POST forbidden")))
            stack.enter_context(patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")))
            stack.enter_context(patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("default HTTP forbidden in fixture")))
            stack.enter_context(patch("ratelette.pilot_native_ingress.NATIVE_PILOT_RUNTIME_ENABLED", True))
            serve_operator_bound_worker(expected_hash)
    finally:
        Path(report_path).write_text(json.dumps({"client_constructions": len(constructor_calls),
            "nowistay_methods": [call["method"] for call in opener.calls],
            "nowistay_routes": [call["path"] for call in opener.calls],
            "pricelabs_reads": len(fixture.read_opener.calls), "python_posts": len(fixture.write_opener.calls)}))
        fixture.doCleanups()


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    else:
        raise SystemExit(2)
