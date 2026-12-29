"""Offline fixture only: real runner with inherited locks and native writes.

No production starter is registered. Providers and sockets are denied/faked.
The parent pins the synthetic packet from this initial fixture frame only.
"""
import base64
import json
import sys
from pathlib import Path
from unittest.mock import patch

from test_pilot_runner import PilotRunnerTests
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_journal import PilotExecutionJournal, _canonical
from ratelette.pilot_live_approval import PilotLiveApprovalStore
from ratelette.pilot_native_effects import NativePilotEffects


root = Path(sys.argv[1])
fixture = PilotRunnerTests(methodName="runTest")
fixture.setUp()
try:
    packet = fixture.packet.as_dict()
    sys.stdout.write(json.dumps(dict(
        kind="fixture-ready", packet=base64.b64encode(fixture.packet._data).decode(),
        body=base64.b64encode(_canonical(packet["request"]["body"])).decode(),
        message_id=fixture.message.message_id, now_ms=int(fixture.clock_mock.return_value.timestamp()*1000))) + "\n")
    sys.stdout.flush()
    if sys.stdin.readline() != "START\n":
        raise ValueError("fixture-not-started")
    effects = NativePilotEffects(input_pipe=sys.stdin, output_pipe=sys.stdout,
        attempt_id="a"*32, inherited_roots={
            role: (root/role, 3+index*2, 4+index*2)
            for index, role in enumerate(("approvals", "journal", "archive"))})
    fixture.approvals = PilotLiveApprovalStore(root/"approvals", native_effects=effects)
    fixture.journal = PilotExecutionJournal(root/"journal", native_effects=effects)
    fixture.archive = PilotEvidenceArchive(root/"archive", native_effects=effects)
    # Local Python durable writes and write-opener construction are forbidden.
    # Only read-only synthetic collectors remain inside the fixed child.
    with patch("ratelette.pilot_journal.os.write", side_effect=AssertionError("local write forbidden")), patch(
        "ratelette.pilot_runner._build_pilot_write_opener", side_effect=AssertionError("Python POST forbidden")):
        result = fixture.run_pilot(native_effects=effects, current_native_authority=effects.observe_owner)
    sys.stdout.write(json.dumps({"kind":"fixture-done", "live_pilot_complete":result.live_pilot_complete,
        "python_fake_posts":len(fixture.write_opener.calls), "phase":fixture.journal.inspect(result.handle)["phase"]})+"\n")
    sys.stdout.flush()
except Exception:
    # Never print private raw exceptions, input bodies, paths or headers.
    sys.stdout.write('{"kind":"fixture-stopped"}\n')
    sys.stdout.flush()
finally:
    fixture.doCleanups()
