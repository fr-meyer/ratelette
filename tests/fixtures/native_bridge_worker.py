"""Test-only private child: real guarded runner, fake providers, denied network."""
import json
import sys
import urllib.request
from pathlib import Path
from unittest.mock import patch

from test_pilot_native_ingress import PilotNativeIngressTests
from ratelette.pilot_collection import PL_ORIGIN
from ratelette.pilot_journal import PilotExecutionHandle
from ratelette.pilot_native_bridge import serve_native_pilot_worker
from ratelette.pilot_native_ingress import bind_native_pilot_handler


directory, mode = Path(sys.argv[1]), sys.argv[2]
fixture = PilotNativeIngressTests(methodName="runTest")
fixture.setUp()
f = fixture.fixture
initial_reads = len(f.read_opener.calls)
checks = 0


def current_owner():
    global checks
    checks += 1
    # This is a deliberately simple fixture owner, not a production grant
    # file/interface. Production must bind the actual current native owner.
    return json.loads((directory / "fixture-owner.json").read_text()) == {"allowed": True}


def report():
    index = f.journal.root / ("execution_" + f.packet.execution_id + ".json")
    phase = None
    if index.exists():
        record = json.loads(index.read_bytes())
        handle = PilotExecutionHandle(record["execution_id"], record["plan_hash"], record["intent_hash"])
        phase = f.journal.inspect(handle)["phase"]
    result = dict(fake_posts=fixture.count(), runtime_reads=len(f.read_opener.calls)-initial_reads,
                  consumed=len(list(f.approvals.root.glob("approval_*.json"))),
                  reserved=index.exists(), phase=phase, current_owner_checks=checks)
    (directory / "fixture-result.json").write_text(json.dumps(result))


def bind(guard):
    handler = bind_native_pilot_handler(
        route=f.route, runtime_enabled=True, current_native_authority=guard,
        packet=f.packet, package=f.package, reason="synthetic bounds",
        approvals=f.approvals, journal=f.journal, archive=f.archive,
        collector=f.collector, safety=f.private.safety, evidence=f.private.evidence,
        credentials=f.collector.credentials, transport=f.transport)

    def handle(payload):
        try:
            return handler(payload)
        finally:
            report()
    return handle


original_request = urllib.request.Request
target = PL_ORIGIN + f.packet.as_dict()["request"]["path"]
def request(*args, **kwargs):
    value = original_request(*args, **kwargs)
    if mode == "http-construction" and value.full_url == target and value.get_method() == "POST":
        (directory / "http-constructed").write_text("synthetic\n")
    return value


original_consume = f.approvals.consume
def consume(*args, **kwargs):
    value = original_consume(*args, **kwargs)
    if mode == "after-consume":
        (directory / "fixture-owner.json").write_text(json.dumps({"allowed": False}))
    return value


# Test bootstrap consumes this ready frame before handing the dedicated pipes
# to the production bridge. It contains synthetic DTOs/roots, never headers.
sys.stdout.write(json.dumps({"payload": fixture.payload, "approvals_root": str(f.approvals.root)}) + "\n")
sys.stdout.flush()
try:
    with patch("urllib.request.Request", side_effect=request), patch.object(
            f.approvals, "consume", side_effect=consume):
        serve_native_pilot_worker(
            bind_handler=bind, input_pipe=sys.stdin, output_pipe=sys.stdout,
            current_native_authority=None if mode == "missing-owner" else current_owner,
            runtime_enabled=mode != "disabled")
    report()
finally:
    fixture.doCleanups()
