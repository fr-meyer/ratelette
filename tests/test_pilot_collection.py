import copy
import io
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from types import SimpleNamespace
from unittest.mock import patch

from ratelette.connectors.nowistay import (
    NOWISTAY_RESOURCE,
    NowistayClient,
    NowistayCredentials,
)
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pilot_collection import (
    GcpPilotEvidenceCollector,
    MAX_BYTES,
    PL_ORIGIN,
    PilotCollectionError,
    _NoRedirect,
    _PinnedPriceLabsClient,
    _digest,
)

DAY = "2026-11-21"
TEST_CREDENTIAL = "PRIVATE_TEST_CREDENTIAL"


class Response(io.BytesIO):
    def __init__(self, data, url, *, status=200, content_type="application/json"):
        super().__init__(data)
        self.url = url
        self.status = status
        self.headers = {"Content-Type": content_type}
        self.socket_timeouts = []
        self.fp = SimpleNamespace(
            raw=SimpleNamespace(
                _sock=SimpleNamespace(settimeout=self.socket_timeouts.append)
            )
        )

    def geturl(self):
        return self.url


class PriceLabsOpener:
    def __init__(self):
        self.calls = []
        self.responses = {
            "/listings/demo": {"id": "demo", "pms": "channex", "currency": "EUR"},
            "/listing_prices": {
                "data": [{
                    "id": "demo",
                    "pms": "channex",
                    "prices": [
                        {"date": DAY, "price": "190", "currency": "EUR"},
                        {"date": "2026-11-22", "price": "200", "currency": "EUR"},
                    ],
                }]
            },
            "/listings/demo/overrides": {
                "overrides": [{
                    "date": DAY,
                    "min_price": 130,
                    "min_price_type": "fixed",
                    "max_price": 305,
                    "max_price_type": "fixed",
                }]
            },
        }
        self.status = 200
        self.content_type = "application/json"
        self.foreign_url = False
        self.raw = None
        self.error = None
        self.before_open = None

    def open(self, request, timeout):
        parsed = urlparse(request.full_url)
        self.calls.append({
            "url": request.full_url,
            "method": request.method,
            "body": None if request.data is None else json.loads(request.data),
            "timeout": timeout,
        })
        if self.before_open:
            self.before_open()
        if self.error:
            raise self.error
        payload = self.responses[parsed.path.removeprefix("/v1")]
        raw = self.raw if self.raw is not None else json.dumps(payload).encode()
        url = "https://untrusted.example/" if self.foreign_url else request.full_url
        return Response(raw, url, status=self.status, content_type=self.content_type)


class NowistayOpener:
    def __init__(self):
        self.calls = []
        self.mode = "ok"
        self.rate = 180

    def open(self, request, timeout):
        parsed = urlparse(request.full_url)
        self.calls.append({
            "method": request.method,
            "path": parsed.path,
            "query": parse_qs(parsed.query),
            "has_authorization": bool(request.headers.get("Authorization")),
            "timeout": timeout,
        })
        if parsed.path == "/public/oauth/token":
            payload = {
                "access_token": "PRIVATE_ACCESS_TOKEN",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "calendar.read",
                "resource": NOWISTAY_RESOURCE,
            }
            if self.mode == "token-scope":
                payload["scope"] = "properties.read"
        else:
            payload = {
                "propertyId": 987654,
                "from": DAY,
                "to": DAY,
                "currency": "EUR",
                "days": [{
                    "date": DAY,
                    "availability": 1,
                    "rate": self.rate,
                    "minStay": 2,
                    "maxStay": 30,
                    "stopSell": False,
                    "closedToArrival": False,
                    "closedToDeparture": False,
                    "restricted": False,
                    "restrictionReasons": [],
                }],
            }
            if self.mode == "wrong-date":
                payload["days"][0]["date"] = "2026-11-22"
            elif self.mode == "wrong-property":
                payload["propertyId"] = 42
            elif self.mode == "wrong-currency":
                payload["currency"] = "USD"
            elif self.mode == "extension":
                payload["bookings"] = [{"guest": "PRIVATE_PROVIDER_DETAIL"}]
            elif self.mode == "secret":
                payload["days"][0]["access_token"] = "PRIVATE_PROVIDER_DETAIL"
        raw = json.dumps(payload).encode()
        content_type = "application/json"
        url = request.full_url
        if self.mode == "malformed" and parsed.path.endswith("/calendar"):
            raw = b"{"
        elif self.mode == "oversize" and parsed.path.endswith("/calendar"):
            raw = b"x" * 2_100_000
        elif self.mode == "non-json" and parsed.path.endswith("/calendar"):
            content_type = "text/html"
        elif self.mode == "redirect" and parsed.path.endswith("/calendar"):
            url = "https://untrusted.example/calendar"
        return Response(raw, url, content_type=content_type)


class PilotCollectionTests(unittest.TestCase):
    def setUp(self):
        # Several higher-level pilot fixtures reuse this test fixture's private
        # temporary root for local manifests.  Keep that shared test contract
        # even though the REST client no longer needs a helper checkout.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.nowistay_opener = NowistayOpener()
        self.nowistay_client = NowistayClient(
            NowistayCredentials("client-id", "PRIVATE_CLIENT_SECRET"),
            allowed_property_ids={987654},
            opener=self.nowistay_opener,
            max_response_bytes=2_000_000,
        )
        self.options = {
            "credentials": PriceLabsCredentials(TEST_CREDENTIAL),
            "nowistay_client": self.nowistay_client,
            "listing_id": "demo",
            "pms": "channex",
            "property_id": "987654",
            "currency": "EUR",
        }
        self.collector = GcpPilotEvidenceCollector(**self.options)
        self.opener = PriceLabsOpener()
        self.patcher = patch(
            "ratelette.pilot_collection.urllib.request.build_opener",
            return_value=self.opener,
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def collect(self, phase="before"):
        return self.collector.collect(stay_date=DAY, phase=phase)

    def test_exact_rest_routes_and_scopes_produce_frozen_evidence(self):
        result = self.collect()
        packet = result.as_dict()
        self.assertEqual(
            [(call["method"], call["path"]) for call in self.nowistay_opener.calls],
            [("POST", "/public/oauth/token"), ("GET", "/public/v1/properties/987654/calendar")],
        )
        self.assertFalse(self.nowistay_opener.calls[0]["has_authorization"])
        self.assertTrue(self.nowistay_opener.calls[1]["has_authorization"])
        self.assertEqual([row["method"] for row in packet["provenance"]["nowistay"]], ["POST", "GET"])
        self.assertEqual([call["method"] for call in self.opener.calls], ["GET", "POST", "GET"])
        self.assertEqual(self.opener.calls[1]["body"], {"listings": [{"pms": "channex", "id": "demo"}]})
        self.assertEqual(self.opener.calls[2]["url"], PL_ORIGIN + "/listings/demo/overrides?pms=channex")
        self.assertEqual(packet["scope"]["stay_date"], DAY)
        self.assertEqual(packet["nowistay_state"]["source"], "nowistay-public-rest")
        self.assertEqual(packet["pricelabs_state"]["summary"]["items"], 1)
        self.assertEqual(len(packet["pricelabs_state"]["items"]), 1)
        for provider in ("pricelabs", "nowistay"):
            self.assertEqual(packet["snapshot_hashes"][provider], _digest(packet["source_snapshots"][provider]))
        rendered = json.dumps(packet)
        for private in (TEST_CREDENTIAL, "PRIVATE_CLIENT_SECRET", "PRIVATE_ACCESS_TOKEN", "Authorization"):
            self.assertNotIn(private, rendered)
        packet["source_snapshots"]["nowistay"]["days"][0]["rate"] = 999
        self.assertEqual(result.as_dict()["source_snapshots"]["nowistay"]["days"][0]["rate"], 180)
        self.assertEqual(len(result.record_hash), 64)
        for key in (
            "writes_enabled", "provider_writes_enabled", "source_authentication_proven",
            "live_pilot_complete", "automatic_retry_allowed", "rollback_authorized",
            "automation_ready",
        ):
            self.assertIs(result.as_dict()[key], False)

    def test_cached_token_still_produces_one_exact_calendar_receipt(self):
        self.collect("before")
        packet = self.collect("after").as_dict()
        self.assertEqual([row["method"] for row in packet["provenance"]["nowistay"]], ["GET"])
        self.assertEqual(packet["provenance"]["nowistay"][0]["query"], {"from": DAY, "to": DAY})

    def test_collector_constructs_a_client_with_its_stricter_transport_bounds(self):
        opener = NowistayOpener()
        supplied = NowistayClient(
            NowistayCredentials("client-id", "PRIVATE_CLIENT_SECRET"),
            allowed_property_ids={987654},
            opener=opener,
            timeout_seconds=90,
            max_response_bytes=2_000_000,
            # Test the configured limit independently of host scheduling.
            monotonic=lambda: 100.0,
        )
        collector = GcpPilotEvidenceCollector(
            **{**self.options, "nowistay_client": supplied, "timeout_seconds": 5}
        )

        collector.collect(stay_date=DAY, phase="before")

        self.assertEqual(len(opener.calls), 2)
        for call in opener.calls:
            self.assertGreater(call["timeout"], 0)
            self.assertLessEqual(call["timeout"], 5.0)
            self.assertEqual(call["timeout"], 5.0)
        self.assertEqual(collector.nowistay_client.max_response_bytes, MAX_BYTES)
        self.assertEqual(supplied.timeout_seconds, 90.0)
        self.assertEqual(supplied.max_response_bytes, 2_000_000)

    def test_extra_override_and_price_controls_are_preserved_without_certification(self):
        self.opener.responses["/listings/demo/overrides"]["overrides"][0]["min_stay"] = 4
        self.opener.responses["/listing_prices"]["data"][0]["prices"][0]["update_children"] = False
        packet = self.collect("after").as_dict()
        self.assertEqual(packet["override_state"]["overrides"][0]["min_stay"], 4)
        self.assertIs(packet["override_state"]["listing_price_row"]["update_children"], False)
        self.assertFalse(packet["live_pilot_complete"])

    def test_bad_date_or_phase_cannot_invoke_a_provider(self):
        for day, phase in (
            ("2026-02-30", "before"), ("2026-11-21T00:00Z", "before"),
            (DAY, "execute"), (None, "after"), (DAY, None),
        ):
            with self.subTest(day=day, phase=phase), self.assertRaises(PilotCollectionError):
                self.collector.collect(stay_date=day, phase=phase)
        self.assertEqual(self.nowistay_opener.calls, [])
        self.assertEqual(self.opener.calls, [])

    def test_invalid_configuration_is_redacted(self):
        wrong_client = NowistayClient(
            NowistayCredentials("client-id", "secret"),
            allowed_property_ids={42}, opener=NowistayOpener(),
        )
        for changes in (
            {"timeout_seconds": float("nan")}, {"timeout_seconds": True},
            {"timeout_seconds": 0}, {"timeout_seconds": 121}, {"currency": "eur"},
            {"property_id": "0987654"}, {"property_id": "0"}, {"listing_id": "x\n"},
            {"credentials": PriceLabsCredentials("PRIVATE\nDETAIL")},
            {"nowistay_client": None}, {"nowistay_client": wrong_client},
        ):
            with self.subTest(changes=list(changes)), self.assertRaisesRegex(
                PilotCollectionError, "^invalid-configuration$"
            ):
                GcpPilotEvidenceCollector(**{**self.options, **changes})

    def test_nowistay_scope_schema_transport_and_scope_fail_before_pricelabs(self):
        for mode in (
            "wrong-date", "wrong-property", "wrong-currency", "extension", "secret",
            "malformed", "oversize", "non-json", "redirect", "token-scope",
        ):
            with self.subTest(mode=mode):
                opener = NowistayOpener()
                opener.mode = mode
                client = NowistayClient(
                    NowistayCredentials("client-id", "PRIVATE_CLIENT_SECRET"),
                    allowed_property_ids={987654}, opener=opener,
                    max_response_bytes=2_000_000,
                )
                collector = GcpPilotEvidenceCollector(**{**self.options, "nowistay_client": client})
                with self.assertRaises(PilotCollectionError) as failure:
                    collector.collect(stay_date=DAY, phase="before")
                self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(failure.exception))
        self.assertEqual(self.opener.calls, [])

    def test_pricelabs_foreign_response_origin_is_refused(self):
        self.opener.foreign_url = True
        with self.assertRaisesRegex(PilotCollectionError, "^provider-response-invalid$"):
            self.collect()
        self.assertEqual(len(self.opener.calls), 1)

    def test_pricelabs_partial_status_or_non_json_response_is_refused(self):
        for status, content in ((206, "application/json"), (202, "application/json"), (200, "text/html")):
            self.opener.status, self.opener.content_type = status, content
            with self.subTest(status=status, content=content), self.assertRaises(PilotCollectionError):
                self.collect()

    def test_pricelabs_response_size_duplicate_keys_and_nonfinite_values_are_refused(self):
        for raw in (b"x" * (MAX_BYTES + 1), b'{"id":1,"id":2}', b'{"price":NaN}', b"invalid"):
            self.opener.raw = raw
            with self.subTest(size=len(raw)), self.assertRaises(PilotCollectionError):
                self.collect()

    def test_pricelabs_credentials_in_response_are_refused(self):
        for key in ("token", "X-Auth-Token", "aws_secret_access_key", "PasswordHash"):
            self.opener.responses["/listings/demo"]["details"] = [{key: "PRIVATE_PROVIDER_DETAIL"}]
            with self.subTest(key=key), self.assertRaisesRegex(PilotCollectionError, "^invalid-evidence$"):
                self.collect()

    def test_pricelabs_http_failure_never_exposes_body(self):
        private_body = io.BytesIO(b"PRIVATE_PROVIDER_DETAIL")
        self.opener.error = HTTPError(PL_ORIGIN, 403, "PRIVATE_PROVIDER_DETAIL", {}, private_body)
        with self.assertRaisesRegex(PilotCollectionError, "^provider-read-unavailable$") as failure:
            self.collect()
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(failure.exception))
        self.assertTrue(private_body.closed)

    def test_pricelabs_cross_listing_payload_is_rejected(self):
        self.opener.responses["/listing_prices"]["data"][0]["id"] = "other"
        with self.assertRaisesRegex(PilotCollectionError, "^pricelabs-raw-scope-invalid$"):
            self.collect()

    def test_listing_detail_foreign_ids_siblings_and_unsupported_data_are_refused(self):
        valid = copy.deepcopy(self.opener.responses["/listings/demo"])
        variants = [
            {**valid, "id": "other"},
            {**valid, "pms": "other"},
            {**valid, "listing_id": "other"},
            {**valid, "property_id": 42},
            {"listings": [valid, {**valid, "id": "other"}]},
            {"listings": [valid], "bookings": [{"guest": "PRIVATE_PROVIDER_DETAIL"}]},
            {**valid, "properties": [{"id": "other"}]},
            {**valid, "notes": {"listing_id": "other"}},
        ]
        for payload in variants:
            self.opener.responses["/listings/demo"] = payload
            with self.subTest(keys=list(payload)), self.assertRaisesRegex(
                PilotCollectionError, "^pricelabs-raw-scope-invalid$"
            ):
                self.collect()

    def test_overrides_foreign_markers_and_ignored_sibling_rows_are_refused(self):
        valid = copy.deepcopy(self.opener.responses["/listings/demo/overrides"])
        variants = [
            {**valid, "id": "other"},
            {**valid, "listing_id": "other"},
            {**valid, "pms": "other"},
            {**valid, "property_id": 42},
            {**valid, "data": [{"id": "other"}]},
            {**valid, "bookings": [{"guest": "PRIVATE_PROVIDER_DETAIL"}]},
        ]
        for field, value in (
            ("listing_id", "other"),
            ("listingId", "other"),
            ("id", "other"),
            ("pms", "other"),
            ("property_id", 42),
        ):
            other = {**valid["overrides"][0], "date": "2026-11-22", field: value}
            variants.append({"overrides": valid["overrides"] + [other]})
        for payload in variants:
            self.opener.responses["/listings/demo/overrides"] = payload
            with self.subTest(keys=list(payload)), self.assertRaisesRegex(
                PilotCollectionError, "^pricelabs-raw-scope-invalid$"
            ):
                self.collect()

    def test_price_groups_private_siblings_or_unknown_controls_are_refused(self):
        valid = copy.deepcopy(self.opener.responses)
        variants = [
            ("listing_prices", {**valid["/listing_prices"], "bookings": []}),
            ("listing_prices", {"data": [{**valid["/listing_prices"]["data"][0], "data": []}]}),
        ]
        for field, value in (
            ("listing_id", "other"),
            ("pms", "other"),
            ("property_id", 42),
            ("unreviewed_control", True),
        ):
            payload = copy.deepcopy(valid["/listing_prices"])
            payload["data"][0]["prices"][1][field] = value
            variants.append(("listing_prices", payload))
        payload = copy.deepcopy(valid["/listings/demo/overrides"])
        payload["overrides"][0]["unreviewed_control"] = True
        variants.append(("listings/demo/overrides", payload))
        for route, payload in variants:
            self.opener.responses = copy.deepcopy(valid)
            self.opener.responses["/" + route] = payload
            with self.subTest(route=route), self.assertRaisesRegex(
                PilotCollectionError, "^pricelabs-raw-scope-invalid$"
            ):
                self.collect()

    def test_observed_pricelabs_container_shapes_are_scoped_and_preserved(self):
        detail = self.opener.responses["/listings/demo"]
        detail.update(name="Synthetic property", tags=["synthetic"], notes=None, base=180)
        self.opener.responses["/listings/demo"] = {"listings": [detail]}
        group = self.opener.responses["/listing_prices"]["data"][0]
        group["data"] = group.pop("prices")
        group["currency"] = "EUR"
        group["group"] = "Synthetic group"
        group["last_refreshed_at"] = "2026-09-27T00:00:00Z"
        self.opener.responses["/listing_prices"] = [group]
        self.opener.responses["/listings/demo/overrides"]["listing_id"] = "demo"
        self.opener.responses["/listings/demo/overrides"]["pms"] = "channex"
        packet = self.collect().as_dict()
        raw = packet["source_snapshots"]["pricelabs"]
        self.assertEqual(raw["listing_detail"], self.opener.responses["/listings/demo"])
        self.assertEqual(raw["listing_prices"], [group])
        self.assertEqual(packet["override_state"]["overrides"], raw["overrides"]["overrides"])

    def test_pricelabs_missing_or_duplicate_dates_and_overrides_are_rejected(self):
        for kind in ("missing-price", "duplicate-price", "missing-override", "duplicate-override"):
            original = copy.deepcopy(self.opener.responses)
            if kind == "missing-price":
                self.opener.responses["/listing_prices"]["data"][0]["prices"] = original["/listing_prices"]["data"][0]["prices"][1:]
            if kind == "duplicate-price":
                self.opener.responses["/listing_prices"]["data"][0]["prices"] *= 2
            if kind == "missing-override":
                self.opener.responses["/listings/demo/overrides"]["overrides"] = []
            if kind == "duplicate-override":
                self.opener.responses["/listings/demo/overrides"]["overrides"] *= 2
            with self.subTest(kind=kind), self.assertRaises(PilotCollectionError):
                self.collect()
            self.opener.responses = original

    def test_reentry_is_refused_before_a_second_provider_read(self):
        entered = threading.Event()
        release = threading.Event()

        def pause():
            entered.set()
            release.wait(2)

        self.opener.before_open = pause
        errors = []
        thread = threading.Thread(target=lambda: self._collect_in_thread(errors))
        thread.start()
        self.assertTrue(entered.wait(1))
        with self.assertRaisesRegex(PilotCollectionError, "^collection-busy$"):
            self.collect()
        release.set()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(self.opener.calls), 3)
        self.assertEqual(len(self.nowistay_opener.calls), 2)

    def _collect_in_thread(self, errors):
        try:
            self.collect()
        except Exception as error:  # pragma: no cover - diagnostic guard
            errors.append(error)

    def test_redirect_handler_refuses_without_following(self):
        with self.assertRaisesRegex(PilotCollectionError, "^provider-redirect-refused$"):
            _NoRedirect().redirect_request(None, None, 302, "PRIVATE", {}, "https://untrusted.example")

    def test_direct_pinned_client_refuses_other_routes_without_network(self):
        client = _PinnedPriceLabsClient(
            PriceLabsCredentials(TEST_CREDENTIAL), listing_id="demo", pms="channex", timeout=1,
        )
        for method, path, query, body in (
            ("POST", "/listings/demo", None, {}),
            ("GET", "/listings/other", None, None),
            ("DELETE", "/listings/demo/overrides", {"pms": "channex"}, None),
        ):
            with self.subTest(method=method, path=path), self.assertRaisesRegex(
                PilotCollectionError, "^provider-scope-mismatch$"
            ):
                client.request(method, path, query=query, body=body)
        self.assertEqual(self.opener.calls, [])


if __name__ == "__main__":
    unittest.main()
