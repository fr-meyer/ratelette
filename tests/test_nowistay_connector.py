import http.client
import io
import json
import math
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
import unittest
from datetime import datetime, timezone
from email.message import Message
from types import SimpleNamespace
from unittest.mock import patch

from ratelette.connectors.nowistay import (
    DateWindow,
    NOWISTAY_ORIGIN,
    NOWISTAY_RESOURCE,
    NowistayClient,
    NowistayCredentials,
    NowistayError,
    UnsafeNowistayOperation,
    _RejectRedirects,
    assert_read_only_operation,
    assert_read_only_route,
)


DAY = "2026-12-01"


def token_payload(**changes):
    payload = {
        "access_token": "secret-access-token",
        "token_type": "Bearer",
        "expires_in": 3600,
        "refresh_token": None,
        "scope": "calendar.read",
        "resource": NOWISTAY_RESOURCE,
    }
    payload.update(changes)
    return payload


def calendar_payload(day=DAY, **changes):
    payload = {
        "propertyId": 987654,
        "from": day,
        "to": day,
        "currency": "EUR",
        "days": [
            {
                "date": day,
                "availability": 1,
                "rate": 180,
                "minStay": 2,
                "maxStay": 30,
                "stopSell": False,
                "closedToArrival": False,
                "closedToDeparture": False,
                "restricted": False,
                "restrictionReasons": [],
            }
        ],
    }
    payload.update(changes)
    return payload


class FakeResponse:
    def __init__(self, payload, *, url, status=200, content_type="application/json", raw=None):
        self.status = status
        self.headers = {"Content-Type": content_type}
        self._url = url
        self._raw = raw if raw is not None else json.dumps(payload).encode("utf-8")
        self._offset = 0
        self.socket_timeouts = []
        self.fp = SimpleNamespace(
            raw=SimpleNamespace(
                _sock=SimpleNamespace(settimeout=self.socket_timeouts.append)
            )
        )

    def read(self, amount=-1):
        return self.read1(amount)

    def read1(self, amount=-1):
        if self._offset >= len(self._raw):
            return b""
        end = len(self._raw) if amount < 0 else min(len(self._raw), self._offset + amount)
        chunk = self._raw[self._offset:end]
        self._offset = end
        return chunk

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, request, *, timeout):
        self.requests.append((request, timeout))
        if not self.responses:
            raise AssertionError("unexpected HTTP call")
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        if callable(response):
            return response(request)
        return response


class SlowDripResponse(FakeResponse):
    def __init__(self, payload, *, url, monotonic_clock, seconds_per_byte):
        super().__init__(payload, url=url)
        self._monotonic_clock = monotonic_clock
        self._seconds_per_byte = seconds_per_byte

    def read1(self, amount=-1):
        self._monotonic_clock[0] += self._seconds_per_byte
        return super().read1(1)


class RedirectingHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self):
        super().__init__()
        self.requests = []

    def https_open(self, request):
        self.requests.append(request)
        headers = Message()
        headers["Location"] = "https://example.invalid/forwarded"
        headers["Content-Type"] = "application/json"
        response = urllib.response.addinfourl(
            io.BytesIO(b""), headers, request.full_url, 302
        )
        response.msg = "Found"
        return response


def token_response(payload=None, **kwargs):
    return FakeResponse(
        payload or token_payload(),
        url=NOWISTAY_ORIGIN + "/public/oauth/token",
        **kwargs,
    )


def calendar_response(payload=None, day=DAY, end_day=None, **kwargs):
    end_day = end_day or day
    url = (
        NOWISTAY_ORIGIN
        + "/public/v1/properties/987654/calendar?"
        + urllib.parse.urlencode({"from": day, "to": end_day})
    )
    return FakeResponse(payload or calendar_payload(day), url=url, **kwargs)


class NowistayConnectorTests(unittest.TestCase):
    def client(self, responses, **kwargs):
        opener = FakeOpener(responses)
        client = NowistayClient(
            NowistayCredentials("client-id", "client-secret"),
            allowed_property_ids={987654},
            opener=opener,
            now=lambda: datetime(2026, 10, 12, 4, 0, tzinfo=timezone.utc),
            **kwargs,
        )
        return client, opener

    def test_calendar_uses_client_credentials_and_fixed_read_only_route(self):
        client, opener = self.client([token_response(), calendar_response()])

        payload = client.calendar(
            property_id="987654", window=DateWindow(start=DAY, end=DAY)
        )

        self.assertEqual(payload["days"][0]["date"], DAY)
        self.assertEqual(len(opener.requests), 2)
        token_request = opener.requests[0][0]
        self.assertEqual(token_request.full_url, NOWISTAY_ORIGIN + "/public/oauth/token")
        self.assertEqual(token_request.method, "POST")
        form = urllib.parse.parse_qs(token_request.data.decode("utf-8"))
        self.assertEqual(form["grant_type"], ["client_credentials"])
        self.assertEqual(form["client_id"], ["client-id"])
        self.assertEqual(form["client_secret"], ["client-secret"])
        self.assertEqual(form["scope"], ["calendar.read"])
        self.assertEqual(form["resource"], [NOWISTAY_RESOURCE])
        calendar_request = opener.requests[1][0]
        self.assertEqual(calendar_request.method, "GET")
        self.assertEqual(calendar_request.get_header("Authorization"), "Bearer secret-access-token")
        receipts = client.calendar_receipts()
        self.assertEqual([row["route"] for row in receipts], [
            "/public/oauth/token", "/public/v1/properties/987654/calendar"
        ])
        serialized = json.dumps(receipts)
        self.assertNotIn("client-secret", serialized)
        self.assertNotIn("secret-access-token", serialized)
        self.assertNotIn("Authorization", serialized)

    def test_credentials_and_client_limits_reject_ambiguous_values(self):
        for client_id, client_secret in (
            ("", "secret"),
            (" client-id", "secret"),
            ("client-id", "secret\n"),
            ("client-id", "x" * 4097),
            ("client-id", ""),
        ):
            with self.subTest(client_id=client_id), self.assertRaises(ValueError) as failure:
                NowistayCredentials(client_id, client_secret)
            if client_secret:
                self.assertNotIn(client_secret, str(failure.exception))
        credentials = NowistayCredentials("client-id", "private-secret")
        self.assertNotIn("private-secret", repr(credentials))
        for changes in (
            {"timeout_seconds": True},
            {"timeout_seconds": math.nan},
            {"timeout_seconds": 0},
            {"max_response_bytes": True},
            {"max_response_bytes": 2048.0},
            {"max_response_bytes": 1000},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                NowistayClient(credentials, allowed_property_ids={987654}, **changes)

    def test_token_is_reused_until_bounded_renewal_is_needed(self):
        clock = [100.0]
        opener = FakeOpener([
            token_response(token_payload(expires_in=60)),
            calendar_response(),
            calendar_response(),
            token_response(token_payload(access_token="new-token", expires_in=60)),
            calendar_response(),
        ])
        client = NowistayClient(
            NowistayCredentials("client-id", "client-secret"),
            allowed_property_ids={987654}, opener=opener, monotonic=lambda: clock[0],
        )
        window = DateWindow(DAY, DAY)
        client.calendar(property_id=987654, window=window)
        clock[0] = 120.0
        client.calendar(property_id=987654, window=window)
        clock[0] = 131.0
        client.calendar(property_id=987654, window=window)
        self.assertEqual([request.method for request, _ in opener.requests], ["POST", "GET", "GET", "POST", "GET"])

    def test_scope_resource_and_expiry_mismatch_fail_before_calendar(self):
        invalid = (
            token_payload(scope="properties.read"),
            token_payload(scope="calendar.read properties.read"),
            {key: value for key, value in token_payload().items() if key != "token_type"},
            token_payload(access_token="private-token\nheader-injection"),
            token_payload(access_token="x" * 16_385),
            token_payload(resource="https://example.invalid/public/v1"),
            token_payload(expires_in=0),
            token_payload(token_type="Basic"),
            {**token_payload(), "unexpected": True},
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                client, opener = self.client([token_response(payload)])
                with self.assertRaises(NowistayError) as failure:
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
                self.assertEqual(len(opener.requests), 1)
                self.assertNotIn(str(payload.get("access_token", "")), str(failure.exception))

    def test_property_route_method_and_window_are_allowlisted(self):
        for operation in ("calendar.patch", "bookings.list", "property.get"):
            with self.subTest(operation=operation), self.assertRaises(UnsafeNowistayOperation):
                assert_read_only_operation(operation)
        assert_read_only_operation("calendar.get")
        for method, route in (
            ("PATCH", "/public/v1/properties/987654/calendar"),
            ("GET", "/public/v1/bookings"),
            ("GET", "/public/v1/properties/other/calendar"),
            ("GET", "/public/v1/properties/0987654/calendar"),
        ):
            with self.subTest(method=method, route=route), self.assertRaises(UnsafeNowistayOperation):
                assert_read_only_route(method, route)
        client, opener = self.client([])
        for property_id, window in (
            (987655, DateWindow(DAY, DAY)),
            (987654, DateWindow("2026-12-02", DAY)),
            (987654, DateWindow("not-a-date", DAY)),
            (987654, DateWindow("2026-01-01", "2028-01-01")),
        ):
            with self.subTest(property_id=property_id, window=window), self.assertRaises((ValueError, UnsafeNowistayOperation)):
                client.calendar(property_id=property_id, window=window)
        self.assertEqual(opener.requests, [])

    def test_redirect_timeout_http_content_type_and_malformed_json_fail_safely(self):
        redirected = token_response()
        redirected._url = "https://example.invalid/token"
        http_error = urllib.error.HTTPError(
            NOWISTAY_ORIGIN + "/public/oauth/token", 503, "provider detail", {}, None
        )
        cases = (
            [redirected],
            [TimeoutError("private timeout detail")],
            [http_error],
            [token_response(content_type="text/html")],
            [token_response(raw=b"not-json")],
        )
        for responses in cases:
            with self.subTest(responses=responses):
                client, _ = self.client(responses)
                with self.assertRaises(NowistayError) as failure:
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
                message = str(failure.exception)
                self.assertNotIn("client-secret", message)
                self.assertNotIn("private", message)

    def test_slow_drip_response_cannot_outlive_whole_request_deadline(self):
        clock = [0.0]
        response = SlowDripResponse(
            token_payload(),
            url=NOWISTAY_ORIGIN + "/public/oauth/token",
            monotonic_clock=clock,
            seconds_per_byte=0.4,
        )
        client, _ = self.client(
            [response],
            monotonic=lambda: clock[0],
            timeout_seconds=1.0,
        )

        with self.assertRaisesRegex(NowistayError, "configured deadline"):
            client.calendar(property_id=987654, window=DateWindow(DAY, DAY))

        self.assertGreaterEqual(clock[0], 1.0)
        self.assertEqual(len(response.socket_timeouts), 3)
        self.assertAlmostEqual(response.socket_timeouts[0], 1.0)
        self.assertLess(response.socket_timeouts[-1], response.socket_timeouts[0])

    def test_default_opener_installs_redirect_refusal_handler(self):
        captured = FakeOpener([])
        with patch(
            "ratelette.connectors.nowistay.urllib.request.build_opener",
            return_value=captured,
        ) as build_opener:
            NowistayClient(
                NowistayCredentials("client-id", "client-secret"),
                allowed_property_ids={987654},
            )

        redirect_handler = next(
            handler for handler in build_opener.call_args.args
            if isinstance(handler, _RejectRedirects)
        )
        self.assertIsInstance(redirect_handler, _RejectRedirects)

    def test_redirect_policy_blocks_token_and_calendar_secrets_before_forwarding(self):
        transport = RedirectingHTTPSHandler()
        opener = urllib.request.build_opener(_RejectRedirects(), transport)
        client = NowistayClient(
            NowistayCredentials("client-id", "client-secret"),
            allowed_property_ids={987654},
            opener=opener,
        )
        requests = (
            lambda: client._request_json(
                "POST",
                "/public/oauth/token",
                form={
                    "grant_type": "client_credentials",
                    "client_id": "client-id",
                    "client_secret": "client-secret",
                    "scope": "calendar.read",
                    "resource": NOWISTAY_RESOURCE,
                },
            ),
            lambda: client._request_json(
                "GET",
                "/public/v1/properties/987654/calendar",
                query={"from": DAY, "to": DAY},
                bearer_token="secret-access-token",
            ),
        )
        for request in requests:
            with self.assertRaisesRegex(NowistayError, "redirect refused"):
                request()

        self.assertEqual(len(transport.requests), 2)
        self.assertTrue(all(
            request.full_url.startswith(NOWISTAY_ORIGIN + "/")
            for request in transport.requests
        ))
        self.assertTrue(all(
            "example.invalid" not in request.full_url
            for request in transport.requests
        ))

    def test_truncated_and_deeply_nested_responses_fail_safely(self):
        deeply_nested = b'{"value":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}"
        cases = (
            [http.client.IncompleteRead(b'{"access_token":', 20)],
            [token_response(raw=deeply_nested)],
        )
        for responses in cases:
            with self.subTest(case=type(responses[0]).__name__):
                client, _ = self.client(responses)
                with self.assertRaises(NowistayError) as failure:
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
                self.assertNotIn("client-secret", str(failure.exception))

    def test_json_and_content_type_are_strict(self):
        duplicate_token = (
            b'{"access_token":"one","access_token":"two","expires_in":3600,'
            b'"token_type":"Bearer","scope":"calendar.read",'
            b'"resource":"https://api.nowistay.com/public/v1"}'
        )
        cases = (
            [token_response(content_type="application/jsonp")],
            [token_response(raw=b'\xff')],
            [token_response(raw=duplicate_token)],
            [token_response(), calendar_response(raw=json.dumps(calendar_payload()).replace('180', 'NaN', 1).encode())],
        )
        for responses in cases:
            with self.subTest(responses=responses):
                client, _ = self.client(responses)
                with self.assertRaises(NowistayError):
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))

    def test_business_request_failure_is_never_replayed(self):
        calendar_url = NOWISTAY_ORIGIN + "/public/v1/properties/987654/calendar"
        error = urllib.error.HTTPError(calendar_url, 503, "PRIVATE_PROVIDER_DETAIL", {}, None)
        client, opener = self.client([token_response(), error, calendar_response()])
        with self.assertRaises(NowistayError) as failure:
            client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
        self.assertEqual(len(opener.requests), 2)
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(failure.exception))

    def test_calendar_restriction_schema_matches_public_openapi(self):
        valid = calendar_payload()
        valid["days"][0].update(
            restricted=True,
            restrictionReasons=[{"code": "cut_off", "scope": "checkIn", "value": 1}],
        )
        client, _ = self.client([token_response(), calendar_response(valid)])
        result = client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
        self.assertEqual(result["days"][0]["restrictionReasons"][0]["code"], "cut_off")

        restricted_without_public_reason = calendar_payload()
        restricted_without_public_reason["days"][0]["restricted"] = True
        client, _ = self.client([
            token_response(), calendar_response(restricted_without_public_reason)
        ])
        result = client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
        self.assertTrue(result["days"][0]["restricted"])
        self.assertEqual(result["days"][0]["restrictionReasons"], [])

        for reason in (
            {"code": "unknown", "scope": "checkIn"},
            {"code": "cut_off", "scope": "unknown"},
            {"code": "cut_off", "scope": "checkIn", "value": True},
            {"code": "cut_off", "scope": "checkIn", "private": "detail"},
        ):
            payload = calendar_payload()
            payload["days"][0].update(restricted=True, restrictionReasons=[reason])
            with self.subTest(reason=reason):
                client, _ = self.client([token_response(), calendar_response(payload)])
                with self.assertRaises(NowistayError):
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))

    def test_calendar_private_note_is_validated_then_dropped(self):
        for note in (None, "Family staying", ""):
            payload = calendar_payload()
            payload["days"][0]["note"] = note
            with self.subTest(note=note):
                client, _ = self.client([token_response(), calendar_response(payload)])
                result = client.calendar(property_id=987654, window=DateWindow(DAY, DAY))
                self.assertNotIn("note", result["days"][0])

        for note in (True, 1, [], {}):
            payload = calendar_payload()
            payload["days"][0]["note"] = note
            with self.subTest(note_type=type(note).__name__):
                client, _ = self.client([token_response(), calendar_response(payload)])
                with self.assertRaisesRegex(NowistayError, "calendar note is invalid"):
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))

    def test_calendar_requires_complete_ordered_multi_day_coverage(self):
        end_day = "2026-12-02"
        complete = calendar_payload()
        complete["to"] = end_day
        second = dict(complete["days"][0])
        second["date"] = end_day
        complete["days"] = [complete["days"][0], second]
        client, _ = self.client([
            token_response(),
            calendar_response(complete, day=DAY, end_day=end_day),
        ])
        result = client.calendar(
            property_id=987654,
            window=DateWindow(DAY, end_day),
        )
        self.assertEqual([row["date"] for row in result["days"]], [DAY, end_day])

        partial = calendar_payload()
        partial["to"] = end_day
        client, _ = self.client([
            token_response(),
            calendar_response(partial, day=DAY, end_day=end_day),
        ])
        with self.assertRaisesRegex(NowistayError, "incomplete date coverage"):
            client.calendar(property_id=987654, window=DateWindow(DAY, end_day))

    def test_oversized_response_fails_closed(self):
        client, _ = self.client([
            token_response(raw=b"{" + b"x" * 2048),
        ], max_response_bytes=1024)
        with self.assertRaisesRegex(NowistayError, "size limit"):
            client.calendar(property_id=987654, window=DateWindow(DAY, DAY))

    def test_calendar_rejects_partial_duplicate_cross_property_and_extensions(self):
        duplicate_days = calendar_payload()
        duplicate_days["days"] = [duplicate_days["days"][0], duplicate_days["days"][0]]
        inconsistent_stay = calendar_payload()
        inconsistent_stay["days"][0].update(minStay=5, maxStay=2)
        reason_without_restriction = calendar_payload()
        reason_without_restriction["days"][0]["restrictionReasons"] = [
            {"code": "cut_off", "scope": "checkIn", "value": 1}
        ]
        invalid_payloads = (
            calendar_payload(propertyId=987655),
            calendar_payload(propertyId=987654.0),
            calendar_payload(propertyId=True),
            calendar_payload(**{"from": "2026-12-02"}),
            calendar_payload(currency=None),
            {**calendar_payload(), "unexpected": True},
            calendar_payload(days=[]),
            duplicate_days,
            inconsistent_stay,
            reason_without_restriction,
            calendar_payload(days=[{**calendar_payload()["days"][0], "unexpected": True}]),
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                day = payload.get("from", DAY)
                client, _ = self.client([token_response(), calendar_response(payload, day=DAY)])
                with self.assertRaises(NowistayError):
                    client.calendar(property_id=987654, window=DateWindow(DAY, DAY))


if __name__ == "__main__":
    unittest.main()
