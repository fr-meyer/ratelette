from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Protocol

from ratelette.connectors.pricelabs import DEFAULT_BASE_URL, PriceLabsCredentials, PriceLabsError, quote_path_part
from ratelette.ranges import parse_date, parse_datetime, parse_money


PRICELABS_WRITE_SCHEMA = "ratelette.pricelabs.write_result/v1"
WRITE_USER_AGENT = "ratelette-pricelabs-writer/0.1"
DEFAULT_MAX_WRITE_DATES = 7


class PriceLabsWriteDisabled(PriceLabsError):
    pass


class PriceLabsWriteValidationError(PriceLabsError, ValueError):
    pass


@dataclass(frozen=True)
class PriceLabsFixedOverride:
    date: str
    price: Decimal
    currency: str
    reason: str
    min_price: Decimal | None = None
    max_price: Decimal | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "date", parse_date(self.date, "date").isoformat())
        object.__setattr__(self, "price", parse_money(self.price, "price"))
        min_price = optional_money(self.min_price, "min_price")
        max_price = optional_money(self.max_price, "max_price")
        object.__setattr__(self, "min_price", min_price)
        object.__setattr__(self, "max_price", max_price)
        currency = self.currency.strip().upper()
        if len(currency) != 3:
            raise PriceLabsWriteValidationError("currency must be a 3-letter code")
        object.__setattr__(self, "currency", currency)
        if not self.reason.strip():
            raise PriceLabsWriteValidationError("reason is required")
        if min_price is not None and max_price is not None and min_price > max_price:
            raise PriceLabsWriteValidationError("min_price must be less than or equal to max_price")
        if min_price is not None and self.price < min_price:
            raise PriceLabsWriteValidationError("fixed price must be greater than or equal to min_price")
        if max_price is not None and self.price > max_price:
            raise PriceLabsWriteValidationError("fixed price must be less than or equal to max_price")

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "date": self.date,
            "price": str(self.price),
            "price_type": "fixed",
            "currency": self.currency,
            "reason": self.reason.strip(),
        }
        if self.min_price is not None:
            payload["min_price"] = money_as_json_number(self.min_price)
            payload["min_price_type"] = "fixed"
        if self.max_price is not None:
            payload["max_price"] = money_as_json_number(self.max_price)
            payload["max_price_type"] = "fixed"
        return payload


@dataclass(frozen=True)
class PriceLabsOverrideBatch:
    listing_id: str
    pms: str
    overrides: list[PriceLabsFixedOverride]
    update_children: bool = False

    def __post_init__(self) -> None:
        if not self.listing_id.strip():
            raise PriceLabsWriteValidationError("listing_id is required")
        if not self.pms.strip():
            raise PriceLabsWriteValidationError("pms is required")
        if not self.overrides:
            raise PriceLabsWriteValidationError("at least one override is required")
        if self.update_children:
            raise PriceLabsWriteValidationError("update_children is not allowed for the first PriceLabs writer")
        dates = [override.date for override in self.overrides]
        if len(set(dates)) != len(dates):
            raise PriceLabsWriteValidationError("duplicate override dates are not allowed")
        if len(dates) > DEFAULT_MAX_WRITE_DATES:
            raise PriceLabsWriteValidationError(
                f"at most {DEFAULT_MAX_WRITE_DATES} override dates are allowed per live write"
            )

    def as_body(self) -> dict[str, Any]:
        return {
            "pms": self.pms.strip(),
            "update_children": False,
            "overrides": [override.as_dict() for override in self.overrides],
        }

    def path(self) -> str:
        return f"/listings/{quote_path_part(self.listing_id.strip())}/overrides"

    def dates(self) -> list[str]:
        return [override.date for override in self.overrides]


@dataclass(frozen=True)
class PriceLabsLiveWriteGate:
    live_write_approved: bool
    approved_by: str
    approval_reference: str
    approved_at: datetime | str
    plan_id: str
    plan_hash: str
    execution_id: str
    after_snapshot_path: str
    exact_dates: list[str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "approved_at", parse_datetime(self.approved_at, "approved_at"))
        normalized_dates = [parse_date(date, "exact_dates").isoformat() for date in self.exact_dates]
        object.__setattr__(self, "exact_dates", normalized_dates)

    def assert_allows(self, batch: PriceLabsOverrideBatch) -> None:
        if not self.live_write_approved:
            raise PriceLabsWriteDisabled("live_write_approved must be true")
        for name in ("approved_by", "approval_reference", "plan_id", "plan_hash", "execution_id", "after_snapshot_path"):
            if not str(getattr(self, name)).strip():
                raise PriceLabsWriteDisabled(f"{name} is required for live PriceLabs writes")
        if sorted(self.exact_dates) != sorted(batch.dates()):
            raise PriceLabsWriteDisabled("approval gate exact_dates must match override dates exactly")

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["approved_at"] = self.approved_at.isoformat()
        return data


@dataclass(frozen=True)
class PriceLabsWriteResult:
    listing_id: str
    pms: str
    path: str
    status_code: int
    response: Any
    request_body: dict[str, Any]
    gate: PriceLabsLiveWriteGate

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PRICELABS_WRITE_SCHEMA,
            "provider": "pricelabs",
            "mode": "live-write",
            "writes_enabled": True,
            "provider_writes_enabled": True,
            "listing_id": self.listing_id,
            "pms": self.pms,
            "path": self.path,
            "status_code": self.status_code,
            "request_body": self.request_body,
            "response": self.response,
            "approval_gate": self.gate.as_dict(),
            "after_snapshot_required": True,
            "rollback_evidence_required": True,
        }


class PriceLabsTransport(Protocol):
    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int, Any]:
        ...


class UrllibPriceLabsTransport:
    def __init__(self, *, base_url: str = DEFAULT_BASE_URL) -> None:
        self.base_url = base_url.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int, Any]:
        url = self.base_url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                content_type = response.headers.get("Content-Type", "")
                status_code = response.status
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise PriceLabsError(f"HTTP {exc.code} from PriceLabs {path}: {detail[:1000]}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise PriceLabsError(f"PriceLabs write request failed for {path}: {exc}") from exc
        if not raw:
            return status_code, None
        if "json" in content_type or raw.strip().startswith(("{", "[")):
            return status_code, json.loads(raw)
        return status_code, {"text": raw}


class PriceLabsOverrideWriter:
    def __init__(
        self,
        credentials: PriceLabsCredentials,
        *,
        transport: PriceLabsTransport | None = None,
        writes_enabled: bool = False,
        timeout: float = 30.0,
    ) -> None:
        if not credentials.credential:
            raise ValueError("PriceLabs API key is required")
        self.credentials = credentials
        self.transport = transport or UrllibPriceLabsTransport()
        self.writes_enabled = writes_enabled
        self.timeout = timeout

    def add_or_update_overrides(
        self,
        batch: PriceLabsOverrideBatch,
        *,
        gate: PriceLabsLiveWriteGate,
    ) -> PriceLabsWriteResult:
        if not self.writes_enabled:
            raise PriceLabsWriteDisabled("PriceLabs writer is disabled")
        gate.assert_allows(batch)
        body = batch.as_body()
        path = batch.path()
        status_code, response = self.transport.request(
            "POST",
            path,
            body=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": WRITE_USER_AGENT,
                "X-API-Key": self.credentials.credential,
            },
            timeout=self.timeout,
        )
        return PriceLabsWriteResult(
            listing_id=batch.listing_id,
            pms=batch.pms,
            path=path,
            status_code=status_code,
            response=response,
            request_body=body,
            gate=gate,
        )


def batch_from_plan_changes(
    *,
    listing_id: str,
    pms: str,
    changes: list[dict[str, Any]],
    reason_prefix: str,
) -> PriceLabsOverrideBatch:
    overrides = []
    for index, change in enumerate(changes, start=1):
        change_listing = str(change.get("listing_id") or "").strip()
        if change_listing != listing_id:
            raise PriceLabsWriteValidationError(
                f"plan change {index} listing_id {change_listing!r} does not match approved listing {listing_id!r}"
            )
        reason = " - ".join(
            part for part in [reason_prefix.strip(), str(change.get("reason") or "").strip()] if part
        )
        overrides.append(
            PriceLabsFixedOverride(
                date=str(change.get("stay_date") or ""),
                price=change.get("after_price"),
                currency=str(change.get("currency") or ""),
                reason=reason,
                min_price=first_present(change, ("min_price", "local_min", "local_min_eur")),
                max_price=first_present(change, ("max_price", "local_max", "local_max_eur")),
            )
        )
    return PriceLabsOverrideBatch(listing_id=listing_id, pms=pms, overrides=overrides)


def optional_money(value: Any, name: str) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    return parse_money(value, name)


def first_present(payload: dict[str, Any], keys: tuple[str, ...]) -> Any | None:
    for key in keys:
        value = payload.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return None


def money_as_json_number(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)
