"""Test-only fixed binding for the actual private pump; no production starter.

All providers/socket effects and Python durable writes are denied or mocked.
The parent supplies inherited descriptors and pins this synthetic ready frame.
"""
import base64
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

from test_pilot_runner import PilotRunnerTests
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_journal import PilotExecutionJournal, _canonical
from ratelette.pilot_live_approval import PilotLiveApprovalStore
from ratelette.pilot_native_effect_worker import serve_native_effect_worker
from ratelette.pilot_native_ingress import bind_native_pilot_handler

root, mode = Path(sys.argv[1]), sys.argv[2]
fixture = PilotRunnerTests(methodName="runTest")
fixture.setUp()
try:
    message = fixture.message
    payload = dict(schema_version="ratelette.native_whatsapp_approval/v1",
        message_id=message.message_id, account_id=message.account_id, agent_id=message.agent_id,
        sender_e164=message.sender_e164, receiver_e164=message.receiver_e164,
        chat_sender_e164=message.chat_sender_e164, chat_kind="direct", from_me=False, forwarded=False,
        sent_at_ms=int(message.sent_at.timestamp()*1000), received_at_ms=int(message.received_at.timestamp()*1000),
        text=message.text, singleton=True, plain_text=True)
    sys.stdout.write(json.dumps(dict(kind="fixture-ready", payload=payload,
        packet=base64.b64encode(fixture.packet._data).decode(),
        body=base64.b64encode(_canonical(fixture.packet.as_dict()["request"]["body"])).decode(),
        now_ms=int(fixture.clock_mock.return_value.timestamp()*1000)))+"\n")
    sys.stdout.flush()
    if mode != "normal":
        frame = json.loads(sys.stdin.readline())
        request = dict(schema_version="ratelette.native_pilot_effects/v1", kind="effect-request",
            attempt_id=frame["attempt_id"], sequence=1, operation="observe")
        if mode == "oversize":
            sys.stdout.write("x"*1500001); sys.stdout.flush()
        elif mode == "duplicate":
            sys.stdout.write(json.dumps(request)[:-1]+',"sequence":2}\n'); sys.stdout.flush()
        elif mode == "pipelined":
            sys.stdout.write((json.dumps(request)+"\n")*2); sys.stdout.flush()
        elif mode == "exit-before-owner":
            sys.stdout.write(json.dumps(request)+"\n"); sys.stdout.flush(); os._exit(0)
        elif mode == "eof":
            os._exit(0)
        elif mode == "ignore-term":
            import signal
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        else:
            raise ValueError()
        # Parent cancellation owns termination; no PID-absence evidence.
        import time
        while True:
            time.sleep(0.05)
    def bind_fixture(_configuration, effects):
        fixture.approvals = PilotLiveApprovalStore(root/"approvals", native_effects=effects)
        fixture.journal = PilotExecutionJournal(root/"journal", native_effects=effects)
        fixture.archive = PilotEvidenceArchive(root/"archive", native_effects=effects)
        return bind_native_pilot_handler(route=fixture.route, runtime_enabled=True,
            current_native_authority=effects.observe_owner, native_effects=effects,
            packet=fixture.packet, package=fixture.package, reason="synthetic bounds",
            approvals=fixture.approvals, journal=fixture.journal, archive=fixture.archive,
            collector=fixture.collector, safety=fixture.private.safety, evidence=fixture.private.evidence,
            credentials=fixture.collector.credentials, transport=fixture.transport)
    with patch("ratelette.pilot_native_ingress.NATIVE_PILOT_RUNTIME_ENABLED", True), patch(
        "ratelette.pilot_journal.os.write", side_effect=AssertionError("Python write forbidden")), patch(
        "ratelette.pilot_runner._build_pilot_write_opener", side_effect=AssertionError("Python POST forbidden")), patch(
        "socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")):
        serve_native_effect_worker(configuration={}, input_pipe=sys.stdin, output_pipe=sys.stdout,
            bind_handler=bind_fixture, inherited_roots={role:(root/role,3+i*2,4+i*2)
                for i,role in enumerate(("approvals","journal","archive"))})
finally:
    fixture.doCleanups()
