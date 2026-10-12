from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ratelette.connectors.nowistay import DateWindow, NowistayClient, NowistayError
from ratelette.connectors.pricelabs import PriceLabsClient, PriceLabsError
from ratelette.nowistay_refresh import normalize_nowistay_current_state
from ratelette.nowistay_live import scoped_calendar_receipts
from ratelette.pricelabs_refresh import fetch_pricelabs_live_refresh
from ratelette.provider_contracts import NOWISTAY_REFRESH_CONTRACT
from ratelette.ranges import parse_date, parse_datetime


MAX_PREFLIGHT_DATES = 7


class LivePreflightReadError(RuntimeError):
    """A required read-only provider observation could not be trusted."""


class GcpLivePreflightReader:
    """Read exact-date provider state through fixed REST clients.

    The Nowistay client permits only client-credentials exchange plus the public
    calendar GET route for the configured property. PriceLabsClient enforces its
    own read-only route allowlist. No provider write or retry is performed.
    """

    def __init__(
        self,
        *,
        pricelabs_client: PriceLabsClient,
        nowistay_client: NowistayClient,
        listing_id: str,
        pms: str,
        property_id: str,
        currency: str = "EUR",
    ) -> None:
        if not listing_id.strip() or not pms.strip():
            raise ValueError("listing and PMS are required")
        if (
            not property_id.isascii()
            or not property_id.isdecimal()
            or int(property_id) < 1
            or str(int(property_id)) != property_id
        ):
            raise ValueError("Nowistay property ID must be a positive integer")
        if len(currency.strip()) != 3 or not currency.isascii() or not currency.isalpha():
            raise ValueError("currency must be a three-letter code")
        self.pricelabs_client = pricelabs_client
        self.nowistay_client = nowistay_client
        self.listing_id = listing_id.strip()
        self.pms = pms.strip()
        self.property_id = property_id
        self.currency = currency.strip().upper()

    def read_current_state(
        self,
        *,
        pms: str,
        listing_id: str,
        exact_dates: list[str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if listing_id != self.listing_id or pms != self.pms:
            raise LivePreflightReadError("live preflight scope differs from configured property")
        if not 1 <= len(exact_dates) <= MAX_PREFLIGHT_DATES:
            raise LivePreflightReadError("live preflight requires one to seven exact dates")
        if len(set(exact_dates)) != len(exact_dates):
            raise LivePreflightReadError("live preflight dates must be unique")
        for stay_date in exact_dates:
            try:
                if parse_date(stay_date, "stay_date").isoformat() != stay_date:
                    raise ValueError("noncanonical date")
            except (TypeError, ValueError) as exc:
                raise LivePreflightReadError("live preflight date is invalid") from exc

        nowistay_items: list[dict[str, Any]] = []
        nowistay_receipts: list[dict[str, Any]] = []
        nowistay_observed: datetime | None = None
        for stay_date in exact_dates:
            try:
                receipt_offset = len(self.nowistay_client.calendar_receipts())
                payload = self.nowistay_client.calendar(
                    property_id=self.property_id,
                    window=DateWindow(start=stay_date, end=stay_date),
                )
                scoped_receipts = scoped_calendar_receipts(
                    self.nowistay_client.calendar_receipts()[receipt_offset:],
                    property_id=self.property_id,
                    window=DateWindow(start=stay_date, end=stay_date),
                )
                observed = parse_datetime(
                    scoped_receipts[0].get("completed_at"), "observed_at"
                )
                nowistay_observed = observed
                nowistay_receipts.extend(scoped_receipts)
                normalized = normalize_nowistay_current_state(
                    payload,
                    listing_id=self.listing_id,
                    property_id=self.property_id,
                    observed_at=observed,
                    default_currency=self.currency,
                    source="nowistay-public-rest",
                    evidence_ref="nowistay-public-rest:calendar",
                )
            except (NowistayError, TypeError, ValueError, KeyError) as exc:
                raise LivePreflightReadError("Nowistay read-only preflight unavailable") from exc
            if (
                not normalized.ok
                or len(normalized.items) != 1
                or normalized.items[0].stay_date != stay_date
            ):
                raise LivePreflightReadError("Nowistay exact-date preflight is incomplete")
            nowistay_items.append(normalized.items[0].as_dict())

        nowistay_state: dict[str, Any] = {
            "schema_version": "ratelette.nowistay.current_state/v1",
            "listing_id": self.listing_id,
            "property_id": self.property_id,
            "source": "nowistay-public-rest",
            "observed_at": nowistay_observed.isoformat(),
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(),
            "errors": [],
            "items": nowistay_items,
            "receipts": nowistay_receipts,
        }
        try:
            pricelabs = fetch_pricelabs_live_refresh(
                self.pricelabs_client,
                pms=self.pms,
                listing_id=self.listing_id,
                property_id=self.property_id,
                observed_at=datetime.now(timezone.utc),
                default_currency=self.currency,
                evidence_ref="pricelabs-customer-api:live-preflight",
            )
        except (PriceLabsError, OSError, ValueError, TypeError) as exc:
            raise LivePreflightReadError("PriceLabs read-only preflight unavailable") from exc
        if not pricelabs.ok:
            raise LivePreflightReadError("PriceLabs read-only preflight is incomplete")
        pricelabs_state = pricelabs.as_dict(include_snapshot=False)
        pricelabs_state["provider_writes_enabled"] = False
        date_set = set(exact_dates)
        pricelabs_state["items"] = [
            row for row in pricelabs_state["items"] if row["stay_date"] in date_set
        ]
        for stay_date in exact_dates:
            if sum(row["stay_date"] == stay_date for row in pricelabs_state["items"]) != 1:
                raise LivePreflightReadError("PriceLabs exact-date preflight is incomplete")
        return nowistay_state, pricelabs_state
