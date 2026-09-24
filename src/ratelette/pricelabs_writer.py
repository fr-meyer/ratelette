from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Protocol

from ratelette.approval_ledger import plan_hash as hash_approved_plan
from ratelette.provider_preflight import check_provider_preflight

from ratelette.connectors.pricelabs import (
    DEFAULT_BASE_URL,
    PriceLabsClient,
    PriceLabsCredentials,
    PriceLabsError,
    quote_path_part,
)
from ratelette.ranges import parse_date, parse_datetime, parse_money


PRICELABS_WRITE_SCHEMA = "ratelette.pricelabs.write_result/v1"
WRITE_USER_AGENT = "ratelette-pricelabs-writer/0.1"
DEFAULT_MAX_WRITE_DATES = 7
FIXED_FINAL_PRICE_EVIDENCE_KEYS = (
    "airbnb_price_tip",
    "airbnb_tip",
    "airbnb_tip_price",
    "fixed_final_price_evidence_ref",
    "fixed_price_evidence_ref",
    "guest_side_evidence_ref",
)
FIXED_FINAL_PRICE_EXCEPTION_KEYS = (
    "allow_fixed_final_price_without_airbnb_tip",
    "fixed_final_price_owner_exception",
    "owner_exception_for_fixed_final_price",
)
MINMAX_READBACK_VERIFIED = "minmax-only-verified"
MINMAX_FLOOR_CLAMP_VERIFIED = "floor-clamp-verified"
MINMAX_READBACK_AMBIGUOUS = "minmax-readback-ambiguous"
MINMAX_FIXED_FINAL_PRESENT = "fixed-final-present"
MINMAX_READBACK_INSUFFICIENT = "insufficient-readback"
MAX_LIVE_PREFLIGHT_AGE_SECONDS = 600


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
class PriceLabsClearFinalPriceKeepMinMaxOverride:
    date: str
    currency: str
    reason: str
    min_price: Decimal
    max_price: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "date", parse_date(self.date, "date").isoformat())
        min_price = parse_money(self.min_price, "min_price")
        max_price = parse_money(self.max_price, "max_price")
        object.__setattr__(self, "min_price", min_price)
        object.__setattr__(self, "max_price", max_price)
        currency = self.currency.strip().upper()
        if len(currency) != 3:
            raise PriceLabsWriteValidationError("currency must be a 3-letter code")
        object.__setattr__(self, "currency", currency)
        if not self.reason.strip():
            raise PriceLabsWriteValidationError("reason is required")
        if min_price > max_price:
            raise PriceLabsWriteValidationError("min_price must be less than or equal to max_price")

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "currency": self.currency,
            "min_price": money_as_json_number(self.min_price),
            "min_price_type": "fixed",
            "max_price": money_as_json_number(self.max_price),
            "max_price_type": "fixed",
            "reason": self.reason.strip(),
        }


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
class PriceLabsClearFinalPriceKeepMinMaxBatch:
    listing_id: str
    pms: str
    overrides: list[PriceLabsClearFinalPriceKeepMinMaxOverride]
    update_children: bool = False

    def __post_init__(self) -> None:
        if not self.listing_id.strip():
            raise PriceLabsWriteValidationError("listing_id is required")
        if not self.pms.strip():
            raise PriceLabsWriteValidationError("pms is required")
        if not self.overrides:
            raise PriceLabsWriteValidationError("at least one override is required")
        if self.update_children:
            raise PriceLabsWriteValidationError("update_children is not allowed for clear-final-price writes")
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


class PriceLabsBatch(Protocol):
    listing_id: str
    pms: str

    def as_body(self) -> dict[str, Any]:
        ...

    def path(self) -> str:
        ...

    def dates(self) -> list[str]:
        ...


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

    def assert_allows(self, batch: PriceLabsBatch) -> None:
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


@dataclass(frozen=True)
class PriceLabsMinMaxReadbackClassification:
    status: str
    reason: str
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    override_price: Decimal | None = None
    final_price: Decimal | None = None
    computed_price: Decimal | None = None
    price_type: str | None = None

    @property
    def is_failure(self) -> bool:
        return self.status == MINMAX_FIXED_FINAL_PRESENT

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "min_price": decimal_as_string_or_none(self.min_price),
            "max_price": decimal_as_string_or_none(self.max_price),
            "override_price": decimal_as_string_or_none(self.override_price),
            "final_price": decimal_as_string_or_none(self.final_price),
            "computed_price": decimal_as_string_or_none(self.computed_price),
            "price_type": self.price_type,
            "is_failure": self.is_failure,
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


class PriceLabsOverrideReader(Protocol):
    def overrides(self, *, pms: str, listing_id: str) -> Any:
        ...


class PriceLabsLivePreflightReader(Protocol):
    def read_current_state(
        self,
        *,
        pms: str,
        listing_id: str,
        exact_dates: list[str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return fresh normalized Nowistay and PriceLabs read-only snapshots."""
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


class LocalFakePriceLabsTransport:
    """Deterministic local transport for apply-approved orchestration tests."""

    def __init__(self, *, fail_on_chunk: int | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_on_chunk = fail_on_chunk

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int, Any]:
        self.calls.append(
            {
                "method": method,
                "path": path,
                "body": body,
                "headers": {key: "[redacted]" if key.lower() == "x-api-key" else value for key, value in headers.items()},
                "timeout": timeout,
            }
        )
        chunk_number = len(self.calls)
        if self.fail_on_chunk == chunk_number:
            return 500, {"ok": False, "error": "fake transport failure"}
        return 200, {
            "ok": True,
            "transport": "local-fake",
            "chunk": chunk_number,
            "dates": [item.get("date") for item in body.get("overrides", [])],
        }



class PriceLabsOverrideWriter:
    def __init__(
        self,
        credentials: PriceLabsCredentials,
        *,
        transport: PriceLabsTransport | None = None,
        live_reader: PriceLabsOverrideReader | None = None,
        preflight_reader: PriceLabsLivePreflightReader | None = None,
        writes_enabled: bool = False,
        local_fake_mode: bool = False,
        timeout: float = 30.0,
    ) -> None:
        if not credentials.credential:
            raise ValueError("PriceLabs API key is required")
        if local_fake_mode and type(transport) is not LocalFakePriceLabsTransport:
            raise ValueError("local_fake_mode requires Ratelette's concrete local fake transport")
        self.credentials = credentials
        self.transport = transport or UrllibPriceLabsTransport()
        self.live_reader = live_reader or PriceLabsClient(credentials, timeout=timeout)
        self.preflight_reader = preflight_reader
        self.writes_enabled = writes_enabled
        self.local_fake_mode = local_fake_mode
        self.timeout = timeout

    def add_or_update_overrides(
        self,
        batch: PriceLabsOverrideBatch,
        *,
        gate: PriceLabsLiveWriteGate,
        live_gate_report: dict[str, Any] | None = None,
        approved_plan: dict[str, Any] | None = None,
    ) -> PriceLabsWriteResult:
        if not self.writes_enabled:
            raise PriceLabsWriteDisabled("PriceLabs writer is disabled")
        gate.assert_allows(batch)
        self._assert_live_preflight(batch, gate, live_gate_report, approved_plan)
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

    def clear_final_price_keep_minmax(
        self,
        batch: PriceLabsClearFinalPriceKeepMinMaxBatch,
        *,
        gate: PriceLabsLiveWriteGate,
        live_gate_report: dict[str, Any] | None = None,
        approved_plan: dict[str, Any] | None = None,
    ) -> PriceLabsWriteResult:
        if not self.writes_enabled:
            raise PriceLabsWriteDisabled("PriceLabs writer is disabled")
        gate.assert_allows(batch)
        live_override_readback = self.live_reader.overrides(
            pms=batch.pms.strip(),
            listing_id=batch.listing_id.strip(),
        )
        assert_no_existing_fixed_final_for_minmax_batch(batch, live_override_readback)
        self._assert_live_preflight(batch, gate, live_gate_report, approved_plan)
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


    def _assert_live_preflight(
        self,
        batch: PriceLabsOverrideBatch | PriceLabsClearFinalPriceKeepMinMaxBatch,
        gate: PriceLabsLiveWriteGate,
        report: dict[str, Any] | None,
        approved_plan: dict[str, Any] | None,
    ) -> None:
        if self.local_fake_mode:
            return
        if report is None or self.preflight_reader is None or approved_plan is None:
            raise PriceLabsWriteDisabled(
                "live writes require an approved plan, ready gate report, and fresh dual-provider preflight reader"
            )
        expected_scope = {"listing_id": batch.listing_id, "dates": batch.dates()}
        approval = report.get("approval")
        entry = approval.get("entry") if isinstance(approval, dict) else None
        plan = report.get("plan")
        preflight = report.get("provider_preflight")
        after_snapshot = report.get("after_snapshot")
        if not (
            report.get("schema_version") == "ratelette.live_apply_gate/v1"
            and report.get("mode") == "live-gate"
            and report.get("live_apply_ready") is True
            and report.get("writes_enabled") is False
            and report.get("provider_writes_enabled") is False
            and report.get("provider") == "pricelabs"
            and report.get("pms") == batch.pms
            and report.get("blocking_codes") == []
            and report.get("scope") == expected_scope
            and isinstance(plan, dict)
            and plan.get("id") == gate.plan_id
            and plan.get("hash") == gate.plan_hash
            and isinstance(approval, dict)
            and approval.get("approved") is True
            and isinstance(entry, dict)
            and entry.get("plan_id") == gate.plan_id
            and entry.get("plan_hash") == gate.plan_hash
            and entry.get("approver") == gate.approved_by
            and entry.get("decision") == "approved"
            and entry.get("decided_at") == gate.approved_at.isoformat()
            and gate.approval_reference == f"approval-ledger:{gate.plan_hash}"
            and isinstance(preflight, dict)
            and preflight.get("ready") is True
            and preflight.get("blocking_codes") == []
            and preflight.get("scope") == {
                "listing_id": batch.listing_id,
                "pms": batch.pms,
                "dates": batch.dates(),
            }
            and isinstance(after_snapshot, dict)
            and after_snapshot.get("required") is True
            and after_snapshot.get("path") == gate.after_snapshot_path
        ):
            raise PriceLabsWriteDisabled("live gate report does not match approved execution scope")
        assert_batch_matches_approved_plan(batch, gate, approved_plan)
        assert_recent_utc_timestamp(
            report.get("generated_at"), now=datetime.now(timezone.utc), label="live gate report"
        )
        nowistay_state, pricelabs_state = self.preflight_reader.read_current_state(
            pms=batch.pms,
            listing_id=batch.listing_id,
            exact_dates=batch.dates(),
        )
        now = datetime.now(timezone.utc)
        assert_recent_utc_timestamp(report.get("generated_at"), now=now, label="live gate report")
        if gate.approved_at > now:
            raise PriceLabsWriteDisabled("approval timestamp cannot be in the future")
        current = check_provider_preflight(
            nowistay_state=nowistay_state,
            pricelabs_state=pricelabs_state,
            listing_id=batch.listing_id,
            pms=batch.pms,
            exact_dates=batch.dates(),
            plan_currencies={item.date: item.currency for item in batch.overrides},
            reference_date=now.date(),
            max_evidence_age_days=0,
        )
        if not current["ready"]:
            raise PriceLabsWriteDisabled(
                "fresh dual-provider preflight blocked: " + ", ".join(current["blocking_codes"])
            )
        for state in (nowistay_state, pricelabs_state):
            assert_recent_utc_timestamp(state.get("observed_at"), now=now, label="provider snapshot")
            for row in state["items"]:
                if row.get("stay_date") in batch.dates():
                    assert_recent_utc_timestamp(row.get("observed_at"), now=now, label="provider row")


def assert_batch_matches_approved_plan(
    batch: PriceLabsOverrideBatch | PriceLabsClearFinalPriceKeepMinMaxBatch,
    gate: PriceLabsLiveWriteGate,
    approved_plan: dict[str, Any],
) -> None:
    if (
        approved_plan.get("id") != gate.plan_id
        or hash_approved_plan(approved_plan) != gate.plan_hash
        or approved_plan.get("mode") != "review-only"
        or approved_plan.get("writes_enabled") is not False
        or approved_plan.get("approval_status") != "reviewable"
        or approved_plan.get("approval_blockers")
    ):
        raise PriceLabsWriteDisabled("approved plan does not match the live execution gate")
    changes = approved_plan.get("changes")
    if not isinstance(changes, list) or len(changes) != len(batch.overrides):
        raise PriceLabsWriteDisabled("approved plan changes do not match the write batch")
    by_date = {}
    for change in changes:
        if not isinstance(change, dict) or change.get("listing_id") != batch.listing_id:
            raise PriceLabsWriteDisabled("approved plan listing does not match the write batch")
        stay_date = change.get("stay_date")
        if stay_date in by_date:
            raise PriceLabsWriteDisabled("approved plan has duplicate dates")
        by_date[stay_date] = change
    if set(by_date) != set(batch.dates()):
        raise PriceLabsWriteDisabled("approved plan dates do not match the write batch")
    for item in batch.overrides:
        change = by_date[item.date]
        if str(change.get("currency") or "").strip().upper() != item.currency:
            raise PriceLabsWriteDisabled("approved plan currency does not match the write batch")
        try:
            expected_min = optional_money(first_present(change, ("min_price", "local_min", "local_min_eur")), "local_min")
            expected_max = optional_money(first_present(change, ("max_price", "local_max", "local_max_eur")), "local_max")
            if isinstance(item, PriceLabsFixedOverride):
                if not has_fixed_final_price_evidence(change):
                    raise PriceLabsWriteDisabled("fixed final price lacks approved evidence")
                if parse_money(change.get("after_price"), "after_price") != item.price:
                    raise PriceLabsWriteDisabled("approved final price does not match the write batch")
            elif isinstance(item, PriceLabsClearFinalPriceKeepMinMaxOverride):
                if has_fixed_final_price_evidence(change):
                    raise PriceLabsWriteDisabled("min/max-only write conflicts with approved fixed-price evidence")
                if expected_min is None or expected_max is None:
                    raise PriceLabsWriteDisabled("min/max-only write requires approved local bounds")
            else:
                raise PriceLabsWriteDisabled("unsupported PriceLabs batch override")
        except (TypeError, ValueError) as exc:
            raise PriceLabsWriteDisabled("approved plan contains invalid price bounds") from exc
        if item.min_price != expected_min or item.max_price != expected_max:
            raise PriceLabsWriteDisabled("approved local bounds do not match the write batch")


def assert_recent_utc_timestamp(value: Any, *, now: datetime, label: str) -> None:
    try:
        observed = parse_datetime(value, label)
    except (TypeError, ValueError) as exc:
        raise PriceLabsWriteDisabled(f"{label} has no valid timestamp") from exc
    age = (now - observed).total_seconds()
    if age < 0 or age > MAX_LIVE_PREFLIGHT_AGE_SECONDS:
        raise PriceLabsWriteDisabled(f"{label} must be from the last 10 minutes")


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
        if not has_fixed_final_price_evidence(change):
            raise PriceLabsWriteValidationError(
                "fixed New Final Price writes require Airbnb-tip/guest-side evidence "
                "or an explicit owner exception; use the clear-final-price/minmax-only path otherwise"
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


def has_fixed_final_price_evidence(change: dict[str, Any]) -> bool:
    for key in FIXED_FINAL_PRICE_EVIDENCE_KEYS:
        if has_value(change.get(key)):
            return True
    for key in FIXED_FINAL_PRICE_EXCEPTION_KEYS:
        if truthy_value(change.get(key)):
            return True
    return False


def classify_minmax_only_readback(
    *,
    override_row: dict[str, Any] | None = None,
    listing_price_row: dict[str, Any] | None = None,
    price_breakdown: dict[str, Any] | None = None,
) -> PriceLabsMinMaxReadbackClassification:
    """Classify readback after a no-tip min/max-only PriceLabs write.

    PriceLabs may echo a `price == min_price` row after min/max-only writes.
    That state is acceptable when breakdown evidence proves a floor clamp.
    """
    override = override_row or {}
    listing = listing_price_row or {}
    breakdown = price_breakdown or {}
    min_price = first_money(
        (override, listing, breakdown),
        ("min_price", "local_min", "minimum_price", "min"),
        "min_price",
    )
    max_price = first_money(
        (override, listing, breakdown),
        ("max_price", "local_max", "maximum_price", "max"),
        "max_price",
    )
    override_price = money_from_mapping(override, ("price",), "override price")
    final_price = first_money(
        (listing, breakdown),
        ("final_price", "final", "listing_override", "listing_price", "price"),
        "final_price",
    )
    computed_price = first_money(
        (breakdown, listing, override),
        (
            "customized_price",
            "computed_price",
            "recommended_price",
            "unclamped_price",
            "price_before_minmax",
            "price_before_min_max",
        ),
        "computed_price",
    )
    price_type = normalized_optional_string(override.get("price_type"))

    if min_price is None or max_price is None:
        return PriceLabsMinMaxReadbackClassification(
            status=MINMAX_READBACK_INSUFFICIENT,
            reason="readback is missing fixed min/max evidence",
            min_price=min_price,
            max_price=max_price,
            override_price=override_price,
            final_price=final_price,
            computed_price=computed_price,
            price_type=price_type,
        )

    if override_price in (None, Decimal("0")) and price_type is None:
        return PriceLabsMinMaxReadbackClassification(
            status=MINMAX_READBACK_VERIFIED,
            reason="readback has min/max bounds and no fixed final price override",
            min_price=min_price,
            max_price=max_price,
            override_price=override_price,
            final_price=final_price,
            computed_price=computed_price,
            price_type=price_type,
        )

    observed_final = final_price if final_price is not None else override_price
    if computed_price is not None and observed_final == min_price and computed_price < min_price:
        return PriceLabsMinMaxReadbackClassification(
            status=MINMAX_FLOOR_CLAMP_VERIFIED,
            reason="computed/customized price is below min_price and final price equals min_price",
            min_price=min_price,
            max_price=max_price,
            override_price=override_price,
            final_price=final_price,
            computed_price=computed_price,
            price_type=price_type,
        )

    if override_price == min_price or final_price == min_price:
        return PriceLabsMinMaxReadbackClassification(
            status=MINMAX_READBACK_AMBIGUOUS,
            reason=(
                "PriceLabs readback echoes price equal to min_price; this is not enough "
                "by itself to prove a forbidden fixed New Final Price"
            ),
            min_price=min_price,
            max_price=max_price,
            override_price=override_price,
            final_price=final_price,
            computed_price=computed_price,
            price_type=price_type,
        )

    return PriceLabsMinMaxReadbackClassification(
        status=MINMAX_FIXED_FINAL_PRESENT,
        reason="readback has a price value that is not explained by the local min floor",
        min_price=min_price,
        max_price=max_price,
        override_price=override_price,
        final_price=final_price,
        computed_price=computed_price,
        price_type=price_type,
    )


def assert_no_existing_fixed_final_for_minmax_batch(
    batch: PriceLabsClearFinalPriceKeepMinMaxBatch,
    live_override_readback: Any,
) -> None:
    if live_override_readback is None:
        raise PriceLabsWriteValidationError(
            "min/max-only writes require fresh live PriceLabs override readback before transport"
        )
    batch_dates = set(batch.dates())
    rows = authoritative_live_override_rows(live_override_readback)
    rows_by_date: dict[str, list[dict[str, Any]]] = {}
    malformed_rows: list[str] = []
    fixed_final_dates: list[str] = []
    for index, row in enumerate(rows):
        date = override_row_date(row)
        if date is None:
            malformed_rows.append(f"row {index + 1} has a missing or invalid date")
            continue
        if not has_live_override_shape(row):
            malformed_rows.append(f"row {index + 1} for {date} has no recognized override fields")
            continue
        try:
            for key in ("price", "final_price", "listing_price", "min_price", "max_price"):
                if has_value(row.get(key)):
                    parse_money(row[key], key)
            has_fixed_final = override_row_has_fixed_final_price(row)
        except ValueError as exc:
            malformed_rows.append(f"row {index + 1} for {date} is malformed: {exc}")
            continue
        rows_by_date.setdefault(date, []).append(row)
        if date in batch_dates and has_fixed_final:
            fixed_final_dates.append(date)

    duplicate_dates = sorted(date for date, date_rows in rows_by_date.items() if len(date_rows) != 1)
    if malformed_rows or duplicate_dates:
        details: list[str] = []
        if duplicate_dates:
            details.append("duplicate dates " + ", ".join(duplicate_dates))
        if malformed_rows:
            details.append("; ".join(malformed_rows))
        raise PriceLabsWriteValidationError(
            "min/max-only write refused: returned live PriceLabs override rows must be unique and valid; "
            + "; ".join(details)
        )
    if fixed_final_dates:
        raise PriceLabsWriteValidationError(
            "min/max-only write refused: existing fixed final PriceLabs override present for dates "
            + ", ".join(sorted(set(fixed_final_dates)))
        )


def authoritative_live_override_rows(payload: Any, *, path: str = "readback") -> list[dict[str, Any]]:
    if isinstance(payload, list):
        rows: list[dict[str, Any]] = []
        for index, item in enumerate(payload):
            if not isinstance(item, dict):
                raise PriceLabsWriteValidationError(
                    f"min/max-only write refused: {path}[{index}] is not an override row"
                )
            if any(key in item for key in ("date", "stay_date", "day")):
                rows.append(item)
            else:
                rows.extend(authoritative_live_override_rows(item, path=f"{path}[{index}]"))
        return rows
    if not isinstance(payload, dict):
        raise PriceLabsWriteValidationError(
            f"min/max-only write refused: {path} is not a PriceLabs override payload"
        )
    if any(key in payload for key in ("date", "stay_date", "day")):
        return [payload]

    # Prefer the explicit override snapshot over sibling listing-price `items`.
    # Listing-price rows describe effective prices, not stored override state.
    for key in ("overrides", "snapshot", "data", "rows", "dates", "items"):
        if key not in payload:
            continue
        value = payload[key]
        if not isinstance(value, (dict, list)):
            raise PriceLabsWriteValidationError(
                f"min/max-only write refused: {path}.{key} is not an override container"
            )
        return authoritative_live_override_rows(value, path=f"{path}.{key}")
    raise PriceLabsWriteValidationError(
        f"min/max-only write refused: {path} has no recognized PriceLabs override rows"
    )


def override_row_date(row: dict[str, Any]) -> str | None:
    for key in ("date", "stay_date", "day"):
        value = row.get(key)
        if has_value(value):
            try:
                return parse_date(str(value), key).isoformat()
            except ValueError:
                return None
    return None


def has_live_override_shape(row: dict[str, Any]) -> bool:
    if override_row_date(row) is None:
        return False
    return any(
        has_value(row.get(key))
        for key in (
            "price",
            "final_price",
            "listing_price",
            "min_price",
            "max_price",
        )
    )


def override_row_has_fixed_final_price(row: dict[str, Any]) -> bool:
    prices = [
        parse_money(row[key], key)
        for key in ("price", "final_price", "listing_price")
        if has_value(row.get(key))
    ]
    return any(price != Decimal("0") for price in prices)


def optional_money(value: Any, name: str) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    return parse_money(value, name)


def first_present(payload: dict[str, Any], keys: tuple[str, ...]) -> Any | None:
    for key in keys:
        value = payload.get(key)
        if has_value(value):
            return value
    return None


def has_value(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def truthy_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "y", "approved"}


def first_money(mappings: tuple[dict[str, Any], ...], keys: tuple[str, ...], name: str) -> Decimal | None:
    for mapping in mappings:
        value = money_from_mapping(mapping, keys, name)
        if value is not None:
            return value
    return None


def money_from_mapping(mapping: dict[str, Any], keys: tuple[str, ...], name: str) -> Decimal | None:
    value = first_present(mapping, keys)
    if value is None:
        return None
    return parse_money(value, name)


def normalized_optional_string(value: Any) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip().lower()


def decimal_as_string_or_none(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def money_as_json_number(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)
