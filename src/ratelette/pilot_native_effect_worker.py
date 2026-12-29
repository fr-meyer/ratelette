"""Private fixed effect worker. No CLI/tool/listener or ambient selectors."""
from __future__ import annotations

import base64
import hashlib
import inspect
import json
import os
import re
import stat
import sys

from ratelette.connectors.nowistay import NowistayClient, NowistayCredentials
from ratelette.pilot_native_effects import NativePilotEffects
from ratelette.pilot_package import _loads
from ratelette.pilot_runner import GuardedPilotResult

START_SCHEMA = "ratelette.native_pilot_starter/v1"
_ROLES = ("approvals", "journal", "archive")


def _fixed_bytes(fd, expected_hash):
    if type(expected_hash) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise ValueError()
    before = os.fstat(fd)
    if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
        or before.st_mode & 0o077 or before.st_nlink != 1 or not 0 < before.st_size <= 1048576):
        raise ValueError()
    os.lseek(fd, 0, os.SEEK_SET)
    data = os.read(fd, 1048577)
    after = os.fstat(fd)
    identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    if (identity(before) != identity(after) or len(data) != before.st_size
        or hashlib.sha256(data).hexdigest() != expected_hash):
        raise ValueError()
    return data


def _build_rest_collector(configuration, *, credentials, packet_scope):
    """Bind only fixed operator data and the starter-owned FD11; no ambient lookup."""
    from ratelette.pilot_collection import GcpPilotEvidenceCollector, MAX_BYTES

    try:
        fields = {"listing_id", "pms", "property_id", "currency", "timeout_seconds", "nowistay_credentials"}
        if type(configuration) is not dict or set(configuration) != fields:
            raise ValueError()
        if (type(packet_scope) is not dict or any(configuration[name] != packet_scope[name]
            for name in ("listing_id", "pms", "property_id", "currency"))):
            raise ValueError()
        property_id = configuration["property_id"]
        if (type(property_id) is not str or not re.fullmatch(r"[1-9][0-9]{0,9}", property_id)
            or int(property_id) > 1_000_000_000):
            raise ValueError()
        pin = configuration["nowistay_credentials"]
        if (type(pin) is not dict or set(pin) != {"path", "sha256"}
            or type(pin["path"]) is not str or not os.path.isabs(pin["path"])
            or os.path.normpath(pin["path"]) != pin["path"]):
            raise ValueError()
        private = _loads(_fixed_bytes(11, pin["sha256"]))
        if type(private) is not dict or set(private) != {"client_id", "client_secret"}:
            raise ValueError()
        client = NowistayClient(NowistayCredentials(**private), allowed_property_ids={int(property_id)},
            timeout_seconds=configuration["timeout_seconds"], max_response_bytes=MAX_BYTES)
        return GcpPilotEvidenceCollector(credentials=credentials, nowistay_client=client,
            **{name: configuration[name] for name in fields - {"nowistay_credentials"}})
    except Exception:
        raise ValueError() from None


def serve_native_effect_worker(*, configuration, input_pipe, output_pipe, bind_handler,
                               inherited_roots):
    """Data-only framing; the private fixed entrypoint owns the handler binding.

    Only tests replace the binding with fake providers. The invocation selects
    no paths, credentials, package, enablement or callback. Native performs all
    journal writes and the POST after fresh actual owner assertions.
    """
    attempt = None
    effects = None
    success = False
    try:
        line = input_pipe.readline(8193)
        if not line.endswith("\n") or len(line.encode()) > 8192:
            raise ValueError()
        frame = _loads(line.encode())
        if (type(frame) is not dict or set(frame) != {"schema_version", "kind", "attempt_id", "payload"}
            or frame["schema_version"] != START_SCHEMA or frame["kind"] != "invoke"
            or type(frame["attempt_id"]) is not str or not re.fullmatch(r"[0-9a-f]{32}", frame["attempt_id"])
            or type(frame["payload"]) is not dict):
            raise ValueError()
        attempt = frame["attempt_id"]
        effects = NativePilotEffects(input_pipe=input_pipe, output_pipe=output_pipe,
                                    attempt_id=attempt, inherited_roots=inherited_roots)
        handler = bind_handler(configuration, effects)
        result = handler(frame["payload"])
        if inspect.iscoroutine(result):
            result.close()
        success = type(result) is GuardedPilotResult and result.manual_review_required is True
    except Exception:
        # Fixed category only; private input/provider exception bodies stay private.
        pass
    finally:
        if effects is not None:
            effects.close()  # Never LOCK_UN or close shared open descriptions.
        if attempt is not None:
            output_pipe.write(json.dumps({"schema_version":START_SCHEMA, "kind":"complete",
                "attempt_id":attempt, "outcome":"manual-review-required" if success else "blocked-or-unresolved"})+"\n")
            output_pipe.flush()
    return success


def _bind_operator_runner(configuration, effects):
    from ratelette.connectors.pricelabs import PriceLabsCredentials
    from ratelette.pilot_archive import PilotEvidenceArchive
    from ratelette.pilot_decision_packet import PilotDecisionPacket
    from ratelette.pilot_evidence_reader import load_private_pilot_evidence_bundle
    from ratelette.pilot_journal import PilotExecutionJournal
    from ratelette.pilot_live_approval import PilotLiveApprovalStore, PilotWhatsAppRoute
    from ratelette.pilot_native_ingress import bind_native_pilot_handler
    from ratelette.pilot_package import load_pilot_approval_package
    from ratelette.pilot_runner import PinnedPilotPriceLabsTransport
    from ratelette.pilot_safety_reader import load_private_pilot_safety_report

    required = {"schema_version", "route", "roots", "packet", "body", "credential", "package", "safety", "evidence", "collector", "reason"}
    if type(configuration) is not dict or set(configuration) != required or configuration["schema_version"] != START_SCHEMA:
        raise ValueError()
    raw = base64.b64decode(configuration["packet"], validate=True)
    data = _loads(raw)
    packet = PilotDecisionPacket(raw, hashlib.sha256(raw).hexdigest(), data["plan_hash"],
        data["approval_entry_hash"], data["request_hash"], data["execution_id"])
    credential = _fixed_bytes(10, configuration["credential"]["sha256"]).decode("utf-8").strip()
    credentials = PriceLabsCredentials(credential)
    collector = _build_rest_collector(configuration["collector"], credentials=credentials, packet_scope=data["scope"])
    roots = configuration["roots"]
    return bind_native_pilot_handler(route=PilotWhatsAppRoute(**configuration["route"]),
        runtime_enabled=True, current_native_authority=effects.observe_owner, native_effects=effects,
        packet=packet, package=load_pilot_approval_package(**configuration["package"]),
        reason=configuration["reason"], approvals=PilotLiveApprovalStore(roots["approvals"], native_effects=effects),
        journal=PilotExecutionJournal(roots["journal"], native_effects=effects),
        archive=PilotEvidenceArchive(roots["archive"], native_effects=effects), collector=collector,
        safety=load_private_pilot_safety_report(**configuration["safety"]),
        evidence=load_private_pilot_evidence_bundle(**configuration["evidence"]), credentials=credentials,
        transport=PinnedPilotPriceLabsTransport(packet=packet))


def serve_operator_bound_worker(expected_configuration_hash):
    """Only the pinned native starter invokes this unregistered entrypoint."""
    from ratelette.pilot_native_ingress import NATIVE_PILOT_RUNTIME_ENABLED

    if not NATIVE_PILOT_RUNTIME_ENABLED:
        return False
    configuration = _loads(_fixed_bytes(9, expected_configuration_hash))
    roots = configuration["roots"]
    if type(roots) is not dict or set(roots) != set(_ROLES):
        raise ValueError()
    return serve_native_effect_worker(configuration=configuration, input_pipe=sys.stdin,
        output_pipe=sys.stdout, bind_handler=_bind_operator_runner,
        inherited_roots={role:(roots[role], 3+index*2, 4+index*2) for index,role in enumerate(_ROLES)})
