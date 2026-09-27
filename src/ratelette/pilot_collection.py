"""Collect bounded, read-only pilot observations; no execution authority."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import ssl
import stat
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ratelette.connectors.pricelabs import PriceLabsClient, PriceLabsCredentials, quote_path_part
from ratelette.live_preflight_reader import NOWISTAY_HELPER, NOWISTAY_READONLY_SERVER, run_nowistay_helper
from ratelette.nowistay_refresh import normalize_nowistay_current_state
from ratelette.pricelabs_refresh import normalize_pricelabs_snapshot, iter_price_rows
from ratelette.pricelabs_writer import authoritative_live_override_rows, override_row_date
from ratelette.ranges import parse_date
from ratelette.pilot_verification import OVERRIDE_SCHEMA

SCHEMA = "ratelette.pilot_collection/v1"
MAX_BYTES = 1_048_576
PL_ORIGIN = "https://api.pricelabs.co/v1"
NS_ENDPOINT = "https://api.nowistay.com/mcp"
_SECRET_KEYS = {"auth", "authentication", "bearer", "jwt", "pwd"}
_SECRET_SUFFIXES = ("authorization", "authorizationheader", "credential", "credentials",
                    "token", "secret", "password", "passwd", "passwordhash",
                    "privatekey", "apikey", "accesskey", "apikeyid", "accesskeyid",
                    "sessionkey", "secretkey", "signingkey", "jwtkey",
                    "cookie", "cookies", "setcookie", "cookieheader")


class PilotCollectionError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _loads(data):
    def invalid_constant(value):
        raise ValueError()
    return json.loads(data, object_pairs_hook=_unique, parse_constant=invalid_constant)


def _freeze(value):
    def check(item, depth=0):
        if depth > 48:
            raise ValueError()
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ValueError()
                folded = "".join(char for char in key.casefold() if char.isalnum())
                if folded in _SECRET_KEYS or folded.endswith(_SECRET_SUFFIXES):
                    raise ValueError()
                check(child, depth + 1)
        elif isinstance(item, (list, tuple)):
            for child in item:
                check(child, depth + 1)
        elif isinstance(item, str) and item.lstrip().startswith(("{", "[")):
            # MCP text blocks may carry JSON inside a string.
            check(_loads(item), depth + 1)
    try:
        check(value)
        data = _canonical(value)
        if len(data) > MAX_BYTES:
            raise ValueError()
        return _loads(data)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise PilotCollectionError("invalid-evidence") from None


def _assert_nowistay_raw_scope(raw, *, property_id, stay_date):
    """Accept the observed ARI shape only, never ignored sibling private data."""
    try:
        bodies = []
        if "days" in raw:
            bodies.append(raw)
        else:
            if not set(raw) <= {"content", "structuredContent", "isError"}:
                raise ValueError()
            if "structuredContent" in raw:
                bodies.append(raw["structuredContent"])
            if "content" in raw:
                content = raw["content"]
                if (not isinstance(content, list) or len(content) != 1
                    or not isinstance(content[0], dict) or set(content[0]) != {"type", "text"}
                    or content[0]["type"] != "text" or not isinstance(content[0]["text"], str)):
                    raise ValueError()
                bodies.append(_loads(content[0]["text"]))
        if not bodies or any(body != bodies[0] for body in bodies[1:]):
            raise ValueError()
        allowed = {"date", "property_id", "price", "rate", "currency", "min_stay", "max_stay",
                   "available", "availability", "total_inventory", "stop_sell",
                   "closed_to_arrival", "closed_to_departure", "is_restricted",
                   "restriction_reasons", "status"}
        reasons = {"min_stay", "max_stay", "closed_to_arrival", "closed_to_departure",
                   "stop_sell", "unavailable", "no_inventory", "sold_out", "rate_missing",
                   "closed", "booked"}
        for body in bodies:
            if (not isinstance(body, dict)
                or set(body) != {"property_id", "start_date", "end_date", "days"}
                or type(body["property_id"]) is not int or body["property_id"] != int(property_id)
                or body["start_date"] != stay_date or body["end_date"] != stay_date
                or not isinstance(body["days"], list) or len(body["days"]) != 1):
                raise ValueError()
            row = body["days"][0]
            if (not isinstance(row, dict) or not set(row) <= allowed
                or row.get("date") != stay_date):
                raise ValueError()
            if "property_id" in row and (type(row["property_id"]) is not int
                                        or row["property_id"] != int(property_id)):
                raise ValueError()
            for key in ("price", "rate"):
                if key in row and row[key] is not None:
                    value = row[key]
                    if (type(value) not in (int, float, str)
                        or isinstance(value, str) and not re.fullmatch(r"[0-9]{1,12}(?:[.][0-9]{1,6})?", value)
                        or not math.isfinite(float(value)) or float(value) < 0):
                        raise ValueError()
            for key in ("min_stay", "max_stay", "availability", "total_inventory"):
                if key in row and row[key] is not None:
                    if type(row[key]) is not int or not 0 <= row[key] <= 1_000_000:
                        raise ValueError()
            for key in ("available", "stop_sell", "closed_to_arrival", "closed_to_departure", "is_restricted"):
                if key in row and type(row[key]) is not bool:
                    raise ValueError()
            if "currency" in row and (not isinstance(row["currency"], str)
                                       or not re.fullmatch(r"[A-Z]{3}", row["currency"])):
                raise ValueError()
            if "restriction_reasons" in row:
                values = row["restriction_reasons"]
                if (not isinstance(values, list) or len(values) > len(reasons)
                    or any(not isinstance(value, str) or value not in reasons for value in values)):
                    raise ValueError()
            if "status" in row and row["status"] not in ("open", "available", "closed", "blocked", "unavailable"):
                raise ValueError()
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        raise PilotCollectionError("nowistay-raw-scope-invalid") from None


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError()
    return stamp


@dataclass(frozen=True)
class CollectedPilotEvidence:
    """Frozen bytes, fresh copies on read; caller cannot mutate captured inputs."""
    _data: bytes

    @property
    def record_hash(self):
        return hashlib.sha256(self._data).hexdigest()

    def as_dict(self):
        return _loads(self._data)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        raise PilotCollectionError("provider-redirect-refused")


class _PinnedPriceLabsClient(PriceLabsClient):
    def __init__(self, credentials, *, listing_id, pms, timeout):
        super().__init__(credentials, timeout=timeout)
        self.listing_id, self.pms = listing_id, pms
        self.receipts = []
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def request(self, method, path, *, query=None, body=None):
        listing_path = "/listings/" + quote_path_part(self.listing_id)
        expected_body = {"listings": [{"pms": self.pms, "id": self.listing_id}]}
        allowed = ((method == "GET" and path == listing_path and query is None and body is None)
                   or (method == "GET" and path == listing_path + "/overrides"
                       and query == {"pms": self.pms} and body is None)
                   or (method == "POST" and path == "/listing_prices"
                       and query is None and body == expected_body))
        if not allowed:
            raise PilotCollectionError("provider-scope-mismatch")
        url = PL_ORIGIN + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Accept": "application/json", "X-API-Key": self.credentials.credential,
                   "User-Agent": "ratelette-pilot-readonly/0.1"}
        data = None if body is None else _canonical(body)
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        started = _now()
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                if (response.geturl() != url or response.status != 200
                    or response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                    != "application/json"):
                    raise PilotCollectionError("provider-response-invalid")
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise PilotCollectionError("provider-response-too-large")
            payload = _freeze(_loads(raw.decode("utf-8")))
            if not isinstance(payload, (dict, list)) or not payload:
                raise PilotCollectionError("provider-response-invalid")
        except PilotCollectionError:
            raise
        except urllib.error.HTTPError as error:
            error.close()
            raise PilotCollectionError("provider-read-unavailable") from None
        except (OSError, ValueError, TypeError, RecursionError):
            raise PilotCollectionError("provider-read-unavailable") from None
        completed = _now()
        if completed < started:
            raise PilotCollectionError("collection-clock-invalid")
        self.receipts.append({
            "provider": "pricelabs", "endpoint": url, "method": method,
            "query": query, "body": body, "started_at": started.isoformat(),
            "completed_at": completed.isoformat(), "response_hash": _digest(payload),
            "origin_policy": "verified-https-no-redirect", "http_status": 200})
        return payload

    def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
        if pms != self.pms or listing_id != self.listing_id or reason or include_neighborhood:
            raise PilotCollectionError("provider-scope-mismatch")
        # Observe stored bounds after effective prices, retaining separate clocks.
        detail = self.listing(listing_id)
        prices = self.listing_prices([{"pms": pms, "id": listing_id}])
        overrides = self.overrides(pms=pms, listing_id=listing_id)
        return {"schema_version": "ratelette.pricelabs.snapshot/v1", "source": "pricelabs",
                "listing": {"pms": pms, "id": listing_id}, "listing_detail": detail,
                "overrides": overrides, "listing_prices": prices}


class GcpPilotEvidenceCollector:
    """Pinned read-only collection only; no ledger/journal reservation or writes."""
    def __init__(self, *, credentials: PriceLabsCredentials, listing_id: str,
                 pms: str, property_id: str, repo_root: str | Path,
                 currency="EUR", node_binary="node", timeout_seconds=60.0):
        try:
            if (type(credentials) is not PriceLabsCredentials
                or not isinstance(credentials.credential, str) or not credentials.credential
                or len(credentials.credential) > 4096
                or any(ord(char) < 32 for char in credentials.credential)):
                raise ValueError()
            if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value)
                   for value in (listing_id, pms)):
                raise ValueError()
            if (not isinstance(property_id, str) or not property_id.isascii()
                or not property_id.isdecimal() or not 0 < int(property_id) <= 1_000_000_000
                or str(int(property_id)) != property_id):
                raise ValueError()
            if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
                raise ValueError()
            if (not isinstance(node_binary, str) or not node_binary.strip()
                or type(timeout_seconds) not in (int, float)
                or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 120):
                raise ValueError()
            self.helper = Path(repo_root).expanduser().resolve() / NOWISTAY_HELPER
        except (ValueError, TypeError, OSError):
            raise PilotCollectionError("invalid-configuration") from None
        self.credentials = credentials
        self.listing_id, self.pms, self.property_id = listing_id, pms, property_id
        self.currency, self.node_binary, self.timeout = currency, node_binary, timeout_seconds
        self._lock = threading.Lock()

    def collect(self, *, stay_date: str, phase: str) -> CollectedPilotEvidence:
        try:
            if (phase not in ("before", "after") or not isinstance(stay_date, str)
                or parse_date(stay_date, "stay_date").isoformat() != stay_date):
                raise ValueError()
        except (ValueError, TypeError):
            raise PilotCollectionError("invalid-collection-scope") from None
        if not self._lock.acquire(blocking=False):
            raise PilotCollectionError("collection-busy")
        try:
            return self._collect(stay_date, phase)
        except PilotCollectionError:
            raise
        except Exception:
            raise PilotCollectionError("collection-unavailable") from None
        finally:
            self._lock.release()

    def _collect(self, stay_date, phase):
        started = _now()
        scope = {"listing_id": self.listing_id, "pms": self.pms,
                 "property_id": self.property_id, "currency": self.currency, "stay_date": stay_date}
        params = {"property_id": int(self.property_id), "start_date": stay_date, "end_date": stay_date}
        if not self.helper.is_file():
            raise PilotCollectionError("nowistay-helper-unavailable")
        try:
            with tempfile.TemporaryDirectory(prefix="ratelette-pilot-collection-") as temporary:
                output = Path(temporary) / "nowistay.json"
                environment = os.environ.copy()
                environment["RATELETTE_NOWISTAY_MCP_SERVER"] = NOWISTAY_READONLY_SERVER
                code = run_nowistay_helper(
                    [self.node_binary, str(self.helper), "pilot-evidence", "get_calendar_ari",
                     json.dumps(params, separators=(",", ":")), str(output)],
                    cwd=self.helper.parent.parent, environment=environment, timeout_seconds=self.timeout)
                if code != 0:
                    raise PilotCollectionError("nowistay-read-unavailable")
                fd = os.open(output, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    info = os.fstat(fd)
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_nlink != 1 or info.st_mode & 0o777 != 0o600 or info.st_size > MAX_BYTES):
                        raise PilotCollectionError("nowistay-response-unsafe")
                    with os.fdopen(fd, "rb", closefd=False) as stream:
                        raw = stream.read(MAX_BYTES + 1)
                finally:
                    os.close(fd)
                if len(raw) > MAX_BYTES:
                    raise PilotCollectionError("nowistay-response-too-large")
                envelope = _freeze(_loads(raw.decode("utf-8")))
            received = _now()
            if (not isinstance(envelope, dict)
                or set(envelope) != {"schema_version", "provenance", "response"}
                or envelope["schema_version"] != "ratelette.nowistay.pilot_read/v1"):
                raise ValueError()
            ns_receipt, ns_raw = envelope["provenance"], envelope["response"]
            expected = {"provider": "nowistay", "endpoint": NS_ENDPOINT,
                        "server": NOWISTAY_READONLY_SERVER, "tool": "get_calendar_ari",
                        "params": params, "mode": "read-only", "writes_enabled": False,
                        "origin_policy": "pinned-mcp-configuration"}
            if (not isinstance(ns_receipt, dict)
                or set(ns_receipt) != set(expected) | {"started_at", "completed_at"}
                or any(ns_receipt[key] != value for key, value in expected.items())
                or ns_receipt["writes_enabled"] is not False
                or not started <= _stamp(ns_receipt["started_at"]) <= _stamp(ns_receipt["completed_at"]) <= received
                or not isinstance(ns_raw, dict)
                or ("isError" in ns_raw and ns_raw["isError"] is not False)):
                raise ValueError()
            _assert_nowistay_raw_scope(ns_raw, property_id=self.property_id, stay_date=stay_date)
            nowistay = normalize_nowistay_current_state(
                ns_raw, listing_id=self.listing_id, property_id=self.property_id,
                observed_at=ns_receipt["completed_at"], default_currency=self.currency,
                source="nowistay-readonly", evidence_ref="nowistay-mcp:pilot-collection")
            if (not nowistay.ok or len(nowistay.items) != 1
                or nowistay.items[0].stay_date != stay_date
                or nowistay.items[0].currency != self.currency):
                raise ValueError()
        except PilotCollectionError:
            raise
        except Exception:
            raise PilotCollectionError("nowistay-evidence-invalid") from None
        client = _PinnedPriceLabsClient(self.credentials, listing_id=self.listing_id,
                                       pms=self.pms, timeout=min(self.timeout, 30))
        snapshot = client.snapshot(pms=self.pms, listing_id=self.listing_id)
        try:
            price_payload = snapshot["listing_prices"]
            groups = price_payload["data"]
            if (not isinstance(groups, list) or len(groups) != 1 or not isinstance(groups[0], dict)
                or str(groups[0].get("id")) != self.listing_id
                or groups[0].get("pms", self.pms) != self.pms):
                raise ValueError()
            pl_stamp = client.receipts[1]["completed_at"]
            pricelabs = normalize_pricelabs_snapshot(
                snapshot, pms=self.pms, listing_id=self.listing_id, property_id=self.property_id,
                observed_at=pl_stamp, default_currency=self.currency,
                evidence_ref="pricelabs-customer-api:pilot-collection",
                asserted_operations=["listing.get", "listing_prices.get", "overrides.get"])
            if not pricelabs.ok:
                raise ValueError()
            pl_state = pricelabs.as_dict(include_snapshot=False)
            pl_state["items"] = [row for row in pl_state["items"] if row["stay_date"] == stay_date]
            if len(pl_state["items"]) != 1 or pl_state["items"][0]["currency"] != self.currency:
                raise ValueError()
            pl_state["summary"].update(items=1, current_prices=1,
                                       date_window={"start": stay_date, "end": stay_date})
            raw_prices = [row for row in iter_price_rows(price_payload) if row.get("date") == stay_date]
            overrides = [row for row in authoritative_live_override_rows(snapshot["overrides"])
                         if override_row_date(row) == stay_date]
            if len(raw_prices) != 1 or len(overrides) != 1 or overrides[0].get("date") != stay_date:
                raise ValueError()
            override_state = {"schema_version": OVERRIDE_SCHEMA,
                "listing_id": self.listing_id, "pms": self.pms, "property_id": self.property_id,
                "currency": self.currency, "source": "pricelabs-readonly", "mode": "read-only",
                "writes_enabled": False, "errors": [], "observed_at": client.receipts[2]["completed_at"],
                "evidence_ref": "pricelabs-customer-api:pilot-collection-overrides",
                "overrides": overrides, "listing_price_row": raw_prices[0]}
            finished = _now()
            if not received <= _stamp(pl_stamp) <= _stamp(client.receipts[2]["completed_at"]) <= finished:
                raise ValueError()
            packet = _freeze({"schema_version": SCHEMA, "mode": "read-only", "phase": phase,
                "scope": scope, "collection_started_at": started.isoformat(),
                "collection_completed_at": finished.isoformat(),
                "nowistay_state": nowistay.as_dict(), "pricelabs_state": pl_state,
                "override_state": override_state,
                "source_snapshots": {"pricelabs": snapshot, "nowistay": ns_raw},
                "provenance": {"pricelabs": client.receipts, "nowistay": ns_receipt},
                "snapshot_hashes": {"pricelabs": _digest(snapshot), "nowistay": _digest(ns_raw),
                                    "pricelabs_state": _digest(pl_state), "nowistay_state": _digest(nowistay.as_dict()),
                                    "override_state": _digest(override_state)},
                "writes_enabled": False, "provider_writes_enabled": False,
                "source_authentication_proven": False, "live_pilot_complete": False,
                "automatic_retry_allowed": False, "rollback_authorized": False,
                "automation_ready": False})
            return CollectedPilotEvidence(_canonical(packet))
        except PilotCollectionError:
            raise
        except Exception:
            raise PilotCollectionError("pricelabs-evidence-invalid") from None
