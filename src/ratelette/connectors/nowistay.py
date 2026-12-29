from __future__ import annotations

import hashlib
import http.client
import json
import math
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Mapping, Protocol


NOWISTAY_ORIGIN = "https://api.nowistay.com"
NOWISTAY_RESOURCE = f"{NOWISTAY_ORIGIN}/public/v1"
TOKEN_PATH = "/public/oauth/token"
CALENDAR_PATH_TEMPLATE = "/public/v1/properties/{property_id}/calendar"
READ_ONLY_OPERATIONS = frozenset({"calendar.get"})
REQUIRED_CALENDAR_SCOPE = "calendar.read"
READ_ONLY_USER_AGENT = "ratelette-nowistay-rest-readonly/1"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RESPONSE_BYTES = 2_000_000
RESPONSE_READ_CHUNK_BYTES = 64 * 1024
TOKEN_RENEWAL_MARGIN_SECONDS = 30
MAX_CALENDAR_DAYS = 730
MAX_CREDENTIAL_COMPONENT_LENGTH = 4096
MAX_BEARER_TOKEN_LENGTH = 16_384

_TOKEN_KEYS = frozenset(
    {"access_token", "token_type", "expires_in", "refresh_token", "scope", "resource"}
)
_CALENDAR_KEYS = frozenset({"propertyId", "from", "to", "currency", "days"})
_CALENDAR_DAY_KEYS = frozenset(
    {
        "date",
        "availability",
        "rate",
        "minStay",
        "maxStay",
        "stopSell",
        "closedToArrival",
        "closedToDeparture",
        "restricted",
        "restrictionReasons",
        "note",
    }
)
_REQUIRED_CALENDAR_DAY_KEYS = frozenset(
    {
        "date",
        "availability",
        "stopSell",
        "closedToArrival",
        "closedToDeparture",
        "restricted",
        "restrictionReasons",
    }
)
_RESTRICTION_KEYS = frozenset({"code", "scope", "value"})
_RESTRICTION_CODES = frozenset(
    {
        "booking_lead_time",
        "closed_to_arrival",
        "closed_to_departure",
        "cut_off",
        "max_days_notice",
        "max_stay",
        "min_stay",
        "other",
        "turnover_days",
        "weekday_check_in_disabled",
        "weekday_check_out_disabled",
    }
)
_RESTRICTION_SCOPES = frozenset({"night", "checkIn", "checkOut", "stay"})


class NowistayError(RuntimeError):
    """A safe, redacted Nowistay REST failure."""


class UnsafeNowistayOperation(NowistayError):
    pass


@dataclass(frozen=True)
class NowistayCredentials:
    client_id: str
    client_secret: str = field(repr=False)

    def __post_init__(self) -> None:
        if not _valid_credential_component(self.client_id):
            raise ValueError("Nowistay client ID is required")
        if not _valid_credential_component(self.client_secret):
            raise ValueError("Nowistay client secret is required")


@dataclass(frozen=True)
class DateWindow:
    start: str
    end: str


@dataclass(frozen=True)
class NowistayReceipt:
    method: str
    route: str
    query: dict[str, str]
    status: int
    started_at: str
    completed_at: str
    response_sha256: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _CachedAccessToken:
    value: str
    expires_at_monotonic: float
    scopes: frozenset[str]
    resource: str


class ResponseLike(Protocol):
    status: int
    headers: Mapping[str, str]

    def read1(self, amount: int = -1) -> bytes: ...

    def geturl(self) -> str: ...

    def __enter__(self) -> "ResponseLike": ...

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> object: ...


class OpenerLike(Protocol):
    def open(self, request: urllib.request.Request, *, timeout: float) -> ResponseLike: ...


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class NowistayClient:
    """Narrow, fail-closed Nowistay calendar REST client.

    The origin, token route, resource, HTTP methods and calendar route are fixed.
    Credentials and access tokens are never included in receipts or exception text.
    Provider calls are not retried. An expired cached token may be renewed once before
    a calendar request; an HTTP failure never triggers an automatic replay.
    """

    def __init__(
        self,
        credentials: NowistayCredentials,
        *,
        allowed_property_ids: set[int] | frozenset[int],
        required_scopes: set[str] | frozenset[str] = frozenset({REQUIRED_CALENDAR_SCOPE}),
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        opener: OpenerLike | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        if not allowed_property_ids or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 1
            for value in allowed_property_ids
        ):
            raise ValueError("Nowistay allowed property IDs must be positive integers")
        normalized_scopes = frozenset(str(scope).strip() for scope in required_scopes)
        if not normalized_scopes or "" in normalized_scopes:
            raise ValueError("Nowistay required scopes are required")
        if normalized_scopes != frozenset({REQUIRED_CALENDAR_SCOPE}):
            raise ValueError("Ratelette Nowistay REST access is limited to calendar.read")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("Nowistay timeout must be positive")
        if (
            isinstance(max_response_bytes, bool)
            or not isinstance(max_response_bytes, int)
            or max_response_bytes < 1024
        ):
            raise ValueError("Nowistay response limit is too small")

        self.credentials = credentials
        self.allowed_property_ids = frozenset(allowed_property_ids)
        self.required_scopes = normalized_scopes
        self.timeout_seconds = float(timeout_seconds)
        self.max_response_bytes = int(max_response_bytes)
        self._monotonic = monotonic
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._opener = opener or urllib.request.build_opener(
            _RejectRedirects(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        )
        self._token: _CachedAccessToken | None = None
        self.receipts: list[NowistayReceipt] = []

    def bounded_copy(
        self,
        *,
        timeout_seconds: float,
        max_response_bytes: int,
    ) -> "NowistayClient":
        """Return a fresh client with tighter caller-owned transport bounds."""
        return NowistayClient(
            self.credentials,
            allowed_property_ids=self.allowed_property_ids,
            required_scopes=self.required_scopes,
            timeout_seconds=min(self.timeout_seconds, timeout_seconds),
            max_response_bytes=min(self.max_response_bytes, max_response_bytes),
            opener=self._opener,
            monotonic=self._monotonic,
            now=self._now,
        )

    def calendar(self, *, property_id: str | int, window: DateWindow) -> dict[str, Any]:
        normalized_property_id = _parse_property_id(property_id)
        if normalized_property_id not in self.allowed_property_ids:
            raise UnsafeNowistayOperation("Nowistay property is outside the configured allowlist")
        start, end = _validate_window(window)
        access_token = self._access_token()
        route = CALENDAR_PATH_TEMPLATE.format(property_id=normalized_property_id)
        payload, receipt = self._request_json(
            "GET",
            route,
            query={"from": start.isoformat(), "to": end.isoformat()},
            bearer_token=access_token,
        )
        try:
            validated = validate_calendar_response(
                payload,
                property_id=normalized_property_id,
                start=start,
                end=end,
            )
        except NowistayError:
            raise
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise NowistayError("Nowistay calendar response is invalid") from exc
        self.receipts.append(receipt)
        return validated

    def calendar_receipts(self) -> list[dict[str, Any]]:
        return [receipt.as_dict() for receipt in self.receipts]

    def _access_token(self) -> str:
        cached = self._token
        if cached is not None and (
            cached.expires_at_monotonic - self._monotonic() > TOKEN_RENEWAL_MARGIN_SECONDS
        ):
            return cached.value
        self._token = self._exchange_client_credentials()
        return self._token.value

    def _exchange_client_credentials(self) -> _CachedAccessToken:
        payload, receipt = self._request_json(
            "POST",
            TOKEN_PATH,
            form={
                "grant_type": "client_credentials",
                "client_id": self.credentials.client_id,
                "client_secret": self.credentials.client_secret,
                "scope": " ".join(sorted(self.required_scopes)),
                "resource": NOWISTAY_RESOURCE,
            },
        )
        token = validate_token_response(payload, required_scopes=self.required_scopes)
        self.receipts.append(receipt)
        return _CachedAccessToken(
            value=token["access_token"],
            expires_at_monotonic=self._monotonic() + token["expires_in"],
            scopes=frozenset(token["scope"].split()),
            resource=token["resource"],
        )

    def _request_json(
        self,
        method: str,
        route: str,
        *,
        query: dict[str, str] | None = None,
        form: dict[str, str] | None = None,
        bearer_token: str | None = None,
    ) -> tuple[dict[str, Any], NowistayReceipt]:
        normalized_method = method.upper()
        assert_read_only_route(normalized_method, route)
        if query is not None and route == TOKEN_PATH:
            raise UnsafeNowistayOperation("Nowistay token requests do not accept query parameters")
        if form is not None and route != TOKEN_PATH:
            raise UnsafeNowistayOperation("Nowistay calendar requests do not accept request bodies")
        if bearer_token is not None and route == TOKEN_PATH:
            raise UnsafeNowistayOperation("Nowistay token exchange must not use a bearer token")
        if bearer_token is None and route != TOKEN_PATH:
            raise UnsafeNowistayOperation("Nowistay calendar requests require a bearer token")

        safe_query = dict(sorted((query or {}).items()))
        url = NOWISTAY_ORIGIN + route
        if safe_query:
            url += "?" + urllib.parse.urlencode(safe_query)
        body = None
        headers = {
            "Accept": "application/json",
            "User-Agent": READ_ONLY_USER_AGENT,
        }
        if form is not None:
            body = urllib.parse.urlencode(form).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if bearer_token is not None:
            headers["Authorization"] = f"Bearer {bearer_token}"

        request = urllib.request.Request(url, data=body, headers=headers, method=normalized_method)
        started_at = _utc_iso(self._now())
        deadline = self._monotonic() + self.timeout_seconds
        try:
            with self._opener.open(
                request,
                timeout=_remaining_request_seconds(deadline, self._monotonic),
            ) as response:
                status = int(response.status)
                final_url = response.geturl()
                if final_url != url:
                    raise NowistayError("Nowistay redirect refused")
                if status != 200:
                    raise NowistayError(f"Nowistay HTTP {status} for {route}")
                content_type = str(response.headers.get("Content-Type", ""))
                media_type = content_type.split(";", 1)[0].strip().lower()
                if media_type != "application/json":
                    raise NowistayError("Nowistay response content type is not JSON")
                raw = _read_response_with_deadline(
                    response,
                    deadline=deadline,
                    monotonic=self._monotonic,
                    max_response_bytes=self.max_response_bytes,
                )
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise NowistayError("Nowistay redirect refused") from exc
            raise NowistayError(f"Nowistay HTTP {exc.code} for {route}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            raise NowistayError(f"Nowistay request failed for {route}") from exc

        if len(raw) > self.max_response_bytes:
            raise NowistayError("Nowistay response exceeds configured size limit")
        try:
            decoded = raw.decode("utf-8", errors="strict")
            payload = json.loads(
                decoded,
                object_pairs_hook=_json_object_without_duplicates,
                parse_constant=_reject_json_constant,
            )
        except (UnicodeError, ValueError, OverflowError, RecursionError) as exc:
            raise NowistayError("Nowistay response is not valid UTF-8 JSON") from exc
        if not isinstance(payload, dict):
            raise NowistayError("Nowistay response must be a JSON object")
        receipt = NowistayReceipt(
            method=normalized_method,
            route=route,
            query=safe_query,
            status=status,
            started_at=started_at,
            completed_at=_utc_iso(self._now()),
            response_sha256=hashlib.sha256(raw).hexdigest(),
        )
        return payload, receipt


def _remaining_request_seconds(
    deadline: float,
    monotonic: Callable[[], float],
) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise NowistayError("Nowistay request exceeded configured deadline")
    return remaining


def _set_response_socket_timeout(response: ResponseLike, timeout_seconds: float) -> None:
    candidates: tuple[tuple[str, ...], ...] = (
        ("fp", "raw", "_sock"),
        ("fp", "fp", "raw", "_sock"),
        ("fp", "_sock"),
        ("_sock",),
    )
    for path in candidates:
        candidate: Any = response
        for attribute in path:
            candidate = getattr(candidate, attribute, None)
            if candidate is None:
                break
        setter = getattr(candidate, "settimeout", None)
        if callable(setter):
            setter(timeout_seconds)
            return
    raise NowistayError("Nowistay response does not expose a bounded read transport")


def _read_response_with_deadline(
    response: ResponseLike,
    *,
    deadline: float,
    monotonic: Callable[[], float],
    max_response_bytes: int,
) -> bytes:
    reader = getattr(response, "read1", None)
    if not callable(reader):
        raise NowistayError("Nowistay response does not support bounded streaming")
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining = _remaining_request_seconds(deadline, monotonic)
        _set_response_socket_timeout(response, remaining)
        amount = min(RESPONSE_READ_CHUNK_BYTES, max_response_bytes + 1 - total)
        chunk = reader(amount)
        if monotonic() > deadline:
            raise NowistayError("Nowistay request exceeded configured deadline")
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise NowistayError("Nowistay response body is invalid")
        data = bytes(chunk)
        if not data:
            return b"".join(chunks)
        chunks.append(data)
        total += len(data)
        if total > max_response_bytes:
            raise NowistayError("Nowistay response exceeds configured size limit")


def assert_read_only_operation(operation: str) -> None:
    if operation not in READ_ONLY_OPERATIONS:
        raise UnsafeNowistayOperation(
            f"Nowistay operation is not in the read-only allowlist: {operation}"
        )


def assert_read_only_route(method: str, route: str) -> None:
    if method == "POST" and route == TOKEN_PATH:
        return
    if method == "GET" and route.startswith("/public/v1/properties/") and route.endswith("/calendar"):
        middle = route[len("/public/v1/properties/") : -len("/calendar")]
        if middle.isascii() and middle.isdecimal() and int(middle) > 0 and str(int(middle)) == middle:
            return
    raise UnsafeNowistayOperation(
        f"Nowistay route is not in the read-only allowlist: {method} {route}"
    )


def validate_token_response(
    payload: dict[str, Any], *, required_scopes: frozenset[str]
) -> dict[str, Any]:
    _reject_extensions(payload, _TOKEN_KEYS, "Nowistay token response")
    access_token = payload.get("access_token")
    token_type = payload.get("token_type")
    expires_in = payload.get("expires_in")
    scope = payload.get("scope")
    resource = payload.get("resource")
    if not _valid_bearer_token(access_token):
        raise NowistayError("Nowistay token response has an invalid access_token")
    if not isinstance(token_type, str) or token_type.lower() != "bearer":
        raise NowistayError("Nowistay token type is not Bearer")
    if isinstance(expires_in, bool) or not isinstance(expires_in, int) or not 1 <= expires_in <= 86_400:
        raise NowistayError("Nowistay token expiry is invalid")
    if not isinstance(scope, str):
        raise NowistayError("Nowistay token scope is missing")
    granted_scopes = frozenset(scope.split())
    if granted_scopes != required_scopes:
        raise NowistayError("Nowistay token scope is not exactly calendar.read")
    if resource != NOWISTAY_RESOURCE:
        raise NowistayError("Nowistay token resource does not match the public API")
    refresh_token = payload.get("refresh_token")
    if refresh_token is not None and not isinstance(refresh_token, str):
        raise NowistayError("Nowistay token refresh metadata is invalid")
    return {
        "access_token": access_token,
        "expires_in": expires_in,
        "scope": scope,
        "resource": resource,
    }


def validate_calendar_response(
    payload: dict[str, Any], *, property_id: int, start: date, end: date
) -> dict[str, Any]:
    _reject_extensions(payload, _CALENDAR_KEYS, "Nowistay calendar response")
    if set(payload) != _CALENDAR_KEYS:
        raise NowistayError("Nowistay calendar response is missing required fields")
    response_property_id = payload.get("propertyId")
    if type(response_property_id) is not int or response_property_id != property_id:
        raise NowistayError("Nowistay calendar response property does not match request")
    if payload.get("from") != start.isoformat() or payload.get("to") != end.isoformat():
        raise NowistayError("Nowistay calendar response window does not match request")
    currency = payload.get("currency")
    if (
        not isinstance(currency, str)
        or len(currency) != 3
        or not currency.isascii()
        or not currency.isalpha()
        or currency != currency.upper()
    ):
        raise NowistayError("Nowistay calendar currency is missing or invalid")
    days = payload.get("days")
    if not isinstance(days, list):
        raise NowistayError("Nowistay calendar days must be a list")
    expected_dates = [
        (start + timedelta(days=offset)).isoformat()
        for offset in range((end - start).days + 1)
    ]
    if len(days) != len(expected_dates):
        raise NowistayError("Nowistay calendar response has incomplete date coverage")
    observed_dates: list[str] = []
    sanitized_days: list[dict[str, Any]] = []
    for row in days:
        if not isinstance(row, dict):
            raise NowistayError("Nowistay calendar row must be an object")
        _validate_calendar_day(row)
        observed_dates.append(row["date"])
        sanitized_row = dict(row)
        sanitized_row.pop("note", None)
        sanitized_days.append(sanitized_row)
    if observed_dates != expected_dates or len(set(observed_dates)) != len(observed_dates):
        raise NowistayError("Nowistay calendar response has duplicate or out-of-window dates")
    sanitized_payload = dict(payload)
    sanitized_payload["days"] = sanitized_days
    return sanitized_payload


def _validate_calendar_day(row: dict[str, Any]) -> None:
    _reject_extensions(row, _CALENDAR_DAY_KEYS, "Nowistay calendar day")
    if not _REQUIRED_CALENDAR_DAY_KEYS.issubset(row):
        raise NowistayError("Nowistay calendar row is missing required fields")
    try:
        canonical = date.fromisoformat(str(row.get("date"))).isoformat()
    except (TypeError, ValueError) as exc:
        raise NowistayError("Nowistay calendar row date is invalid") from exc
    if canonical != row.get("date"):
        raise NowistayError("Nowistay calendar row date is not canonical")
    availability = row.get("availability")
    if isinstance(availability, bool) or not isinstance(availability, int) or availability < 0:
        raise NowistayError("Nowistay calendar availability is invalid")
    rate = row.get("rate")
    if rate is not None and (
        isinstance(rate, bool)
        or not isinstance(rate, (int, float))
        or not math.isfinite(rate)
        or rate < 0
    ):
        raise NowistayError("Nowistay calendar rate is invalid")
    for key in ("minStay", "maxStay"):
        value = row.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
            raise NowistayError(f"Nowistay calendar {key} is invalid")
    if (
        row.get("minStay") is not None
        and row.get("maxStay") is not None
        and row["maxStay"] < row["minStay"]
    ):
        raise NowistayError("Nowistay calendar stay limits are inconsistent")
    for key in ("stopSell", "closedToArrival", "closedToDeparture", "restricted"):
        if not isinstance(row.get(key), bool):
            raise NowistayError(f"Nowistay calendar {key} is invalid")
    restrictions = row.get("restrictionReasons")
    if not isinstance(restrictions, list):
        raise NowistayError("Nowistay calendar restrictionReasons is invalid")
    note = row.get("note")
    if note is not None and not isinstance(note, str):
        raise NowistayError("Nowistay calendar note is invalid")
    # The public OpenAPI schema permits an empty reason list even when the
    # provider marks the day restricted. Keep that schema-valid state closed,
    # but reject the opposite contradiction: reasons on an unrestricted day.
    if restrictions and not row["restricted"]:
        raise NowistayError("Nowistay calendar restriction state is inconsistent")
    for restriction in restrictions:
        if not isinstance(restriction, dict):
            raise NowistayError("Nowistay calendar restriction must be an object")
        _reject_extensions(restriction, _RESTRICTION_KEYS, "Nowistay calendar restriction")
        if restriction.get("code") not in _RESTRICTION_CODES:
            raise NowistayError("Nowistay calendar restriction code is invalid")
        if restriction.get("scope") not in _RESTRICTION_SCOPES:
            raise NowistayError("Nowistay calendar restriction scope is invalid")
        value = restriction.get("value")
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise NowistayError("Nowistay calendar restriction value is invalid")


def _validate_window(window: DateWindow) -> tuple[date, date]:
    try:
        start = date.fromisoformat(window.start)
        end = date.fromisoformat(window.end)
    except (TypeError, ValueError) as exc:
        raise ValueError("Nowistay calendar dates must use YYYY-MM-DD") from exc
    if start.isoformat() != window.start or end.isoformat() != window.end:
        raise ValueError("Nowistay calendar dates must be canonical")
    if end < start:
        raise ValueError("Nowistay calendar end must not precede start")
    if (end - start).days + 1 > MAX_CALENDAR_DAYS:
        raise ValueError("Nowistay calendar window exceeds 730 days")
    return start, end


def _parse_property_id(value: str | int) -> int:
    if isinstance(value, bool):
        raise ValueError("Nowistay property ID must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Nowistay property ID must be a positive integer") from exc
    if parsed < 1 or str(parsed) != str(value):
        raise ValueError("Nowistay property ID must be a positive integer")
    return parsed


def _reject_extensions(payload: Mapping[str, Any], allowed: frozenset[str], label: str) -> None:
    extra = set(payload).difference(allowed)
    if extra:
        raise NowistayError(f"{label} contains unsupported schema extensions")


def _valid_credential_component(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_CREDENTIAL_COMPONENT_LENGTH
        and value == value.strip()
        and value.isprintable()
    )


def _valid_bearer_token(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_BEARER_TOKEN_LENGTH
        and value.isascii()
        and all(33 <= ord(character) <= 126 for character in value)
    )


def _json_object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number: {value}")


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Nowistay receipt clock must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()
