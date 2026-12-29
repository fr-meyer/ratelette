"""Pinned synthetic descriptor -> exact REST collector; no provider sockets."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import urllib.request
from unittest.mock import patch

from ratelette.connectors.nowistay import NowistayClient
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_collection import GcpPilotEvidenceCollector, MAX_BYTES
from ratelette.pilot_native_effect_worker import _build_rest_collector
from test_pilot_collection import DAY, NowistayOpener, PriceLabsOpener


class NativeRestAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "synthetic-nowistay.json"
        self.private = {"client_id": "FAKE-NATIVE-CLIENT", "client_secret": "FAKE-NATIVE-SECRET"}
        self.write(json.dumps(self.private).encode())
        self.scope = dict(listing_id="demo", pms="channex", property_id="987654", currency="EUR")
        self.configuration = {**self.scope, "timeout_seconds": 2.0,
            "nowistay_credentials": {"path": str(self.path), "sha256": self.digest}}
        self.credentials = PriceLabsCredentials("FAKE-NATIVE-KEY")
        self.nowistay = NowistayOpener()
        self.pricelabs = PriceLabsOpener()
        self.connect = patch("socket.socket.connect", side_effect=AssertionError("sockets forbidden"))
        self.connect.start(); self.addCleanup(self.connect.stop)
        self.dns = patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden"))
        self.dns.start(); self.addCleanup(self.dns.stop)

    def write(self, raw):
        self.path.write_bytes(raw)
        self.path.chmod(0o600)
        self.digest = hashlib.sha256(raw).hexdigest()

    def build(self, configuration=None, *, offline=False):
        configuration = self.configuration if configuration is None else configuration
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        self.addCleanup(os.close, fd)
        from ratelette.pilot_native_effect_worker import _fixed_bytes
        def fixed_bytes(number, digest):
            self.assertEqual(number, 11)
            return _fixed_bytes(fd, digest)
        with patch("ratelette.pilot_native_effect_worker._fixed_bytes", side_effect=fixed_bytes):
            if offline:
                def constructor(*args, **kwargs):
                    return NowistayClient(*args, **kwargs, opener=self.nowistay)
                with patch("ratelette.pilot_native_effect_worker.NowistayClient", side_effect=constructor):
                    return _build_rest_collector(configuration,
                        credentials=self.credentials, packet_scope=self.scope)
            return _build_rest_collector(configuration,
                credentials=self.credentials, packet_scope=self.scope)

    def assert_blocked(self, configuration=None):
        with self.assertRaises(ValueError) as caught:
            self.build(configuration)
        self.assertEqual(str(caught.exception), "")
        self.assertEqual(self.nowistay.calls, [])
        self.assertEqual(self.pricelabs.calls, [])

    def test_real_client_default_transport_is_preserved_without_any_provider_call(self):
        collector = self.build()
        self.assertIs(type(collector), GcpPilotEvidenceCollector)
        self.assertIs(type(collector.nowistay_client), NowistayClient)
        self.assertIsInstance(collector.nowistay_client._opener, urllib.request.OpenerDirector)
        self.assertEqual(collector.nowistay_client.allowed_property_ids, frozenset({987654}))
        self.assertEqual(collector.nowistay_client.required_scopes, frozenset({"calendar.read"}))
        self.assertEqual(collector.nowistay_client.timeout_seconds, 2.0)
        self.assertEqual(collector.nowistay_client.max_response_bytes, MAX_BYTES)
        self.assertEqual(self.nowistay.calls, [])

    def test_exact_collector_performs_only_fake_rest_routes(self):
        collector = self.build(offline=True)
        with patch("ratelette.pilot_collection.urllib.request.build_opener", return_value=self.pricelabs):
            result = collector.collect(stay_date=DAY, phase="before")
        self.assertEqual(result.as_dict()["scope"]["property_id"], "987654")
        self.assertEqual([call["path"] for call in self.nowistay.calls],
            ["/public/oauth/token", "/public/v1/properties/987654/calendar"])
        self.assertEqual(len(self.pricelabs.calls), 3)

    def test_selector_extra_missing_or_wrong_packet_scope_is_refused(self):
        cases = []
        for key in self.configuration:
            item = copy.deepcopy(self.configuration); del item[key]; cases.append(item)
        for key, value in [("opener", {}), ("required_scopes", ["properties.read"]),
                           ("origin", "https://untrusted.invalid"), ("node_binary", "/fake")]:
            cases.append({**self.configuration, key: value})
        for key in self.scope:
            cases.append({**self.configuration, key: "other"})
        for value in [True, 0, 121, float("inf")]:
            cases.append({**self.configuration, "timeout_seconds": value})
        for item in cases:
            with self.subTest(keys=sorted(item)):
                self.assert_blocked(item)

    def test_property_syntax_and_pin_shape_are_refused(self):
        for value in ["0987654", "0", "-1", "1000000001", 987654, True]:
            original = self.scope["property_id"]
            self.scope["property_id"] = value
            try: self.assert_blocked({**self.configuration, "property_id": value})
            finally: self.scope["property_id"] = original
        for pin in [{}, {"path": "relative", "sha256": self.digest},
                    {"path": str(self.path), "sha256": "0"*64},
                    {**self.configuration["nowistay_credentials"], "fd": 99}]:
            self.assert_blocked({**self.configuration, "nowistay_credentials": pin})

    def test_private_json_missing_extra_duplicate_or_malformed_values_are_refused(self):
        for raw in [b"{", b"[]", b'{}',
                    b'{"client_id":"FAKE","client_secret":"one","client_secret":"two"}',
                    json.dumps({**self.private, "scope": "properties.read"}).encode(),
                    json.dumps({**self.private, "client_secret": ""}).encode(),
                    json.dumps({**self.private, "client_secret": "PRIVATE\nDETAIL"}).encode(),
                    json.dumps({**self.private, "client_secret": 9}).encode()]:
            self.write(raw)
            self.assert_blocked({**self.configuration,
                "nowistay_credentials": {"path": str(self.path), "sha256": self.digest}})

    def test_descriptor_hash_permission_link_and_mutation_checks_are_reused(self):
        self.path.chmod(0o644); self.assert_blocked(); self.path.chmod(0o600)
        alias = self.path.with_name("alias")
        os.link(self.path, alias); self.assert_blocked(); alias.unlink()
        self.path.write_bytes(b'changed'); self.assert_blocked()


if __name__ == "__main__":
    unittest.main()
