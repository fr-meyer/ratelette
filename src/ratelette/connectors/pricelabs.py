from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


DEFAULT_BASE_URL = "https://api.pricelabs.co/v1"
READ_ONLY_USER_AGENT = "ratelette-pricelabs-readonly/0.1"


class PriceLabsError(RuntimeError):
    pass


class UnsafePriceLabsRoute(PriceLabsError):
    pass


@dataclass(frozen=True)
class PriceLabsCredentials:
    credential: str


class PriceLabsClient:
    def __init__(
        self,
        credentials: PriceLabsCredentials,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        if not credentials.credential:
            raise ValueError("PriceLabs API key is required")
        self.credentials = credentials
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def listings(self) -> Any:
        return self.request("GET", "/listings")

    def listing(self, listing_id: str) -> Any:
        return self.request("GET", f"/listings/{quote_path_part(listing_id)}")

    def overrides(self, *, pms: str, listing_id: str) -> Any:
        return self.request(
            "GET",
            f"/listings/{quote_path_part(listing_id)}/overrides",
            query={"pms": pms},
        )

    def listing_prices(self, listings: list[dict[str, str]], *, reason: bool = False) -> Any:
        body: dict[str, Any] = {"listings": listings}
        if reason:
            body["reason"] = True
        return self.request("POST", "/listing_prices", body=body)

    def neighborhood_data(self, *, pms: str, listing_id: str) -> Any:
        return self.request(
            "GET",
            "/neighborhood_data",
            query={"pms": pms, "listing_id": listing_id},
        )

    def snapshot(
        self,
        *,
        pms: str,
        listing_id: str,
        reason: bool = False,
        include_neighborhood: bool = False,
    ) -> dict[str, Any]:
        listing = {"pms": pms, "id": listing_id}
        snapshot: dict[str, Any] = {
            "schema_version": "ratelette.pricelabs.snapshot/v1",
            "source": "pricelabs",
            "listing": listing,
            "listing_detail": self.listing(listing_id),
            "overrides": self.overrides(pms=pms, listing_id=listing_id),
            "listing_prices": self.listing_prices([listing], reason=reason),
        }
        if include_neighborhood:
            snapshot["neighborhood_data"] = self.neighborhood_data(pms=pms, listing_id=listing_id)
        return snapshot

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        assert_read_only_route(method, path)
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)

        data = None
        headers = {
            "Accept": "application/json",
            "User-Agent": READ_ONLY_USER_AGENT,
            "X-API-Key": self.credentials.credential,
        }
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                content_type = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise PriceLabsError(f"HTTP {exc.code} from PriceLabs {path}: {detail[:1000]}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise PriceLabsError(f"PriceLabs request failed for {path}: {exc}") from exc

        if not raw:
            return None
        if "json" in content_type or raw.strip().startswith(("{", "[")):
            return json.loads(raw)
        return {"text": raw}


def quote_path_part(value: str) -> str:
    if not value:
        raise ValueError("path value is required")
    return urllib.parse.quote(value, safe="")


def assert_read_only_route(method: str, path: str) -> None:
    normalized_method = method.upper()
    if normalized_method == "GET" and path == "/listings":
        return
    if normalized_method == "GET" and re.fullmatch(r"/listings/[^/]+", path):
        return
    if normalized_method == "GET" and re.fullmatch(r"/listings/[^/]+/overrides", path):
        return
    if normalized_method == "GET" and path == "/neighborhood_data":
        return
    if normalized_method == "POST" and path == "/listing_prices":
        return
    raise UnsafePriceLabsRoute(f"PriceLabs route is not in the read-only allowlist: {method} {path}")
