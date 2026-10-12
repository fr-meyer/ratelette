from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from ratelette.ranges import parse_datetime, parse_reference_date


PROVIDER_PREFLIGHT_SCHEMA = "ratelette.provider_preflight/v1"
PROVIDER_SPECS = {
    "nowistay": ("ratelette.nowistay.current_state/v1", "nowistay-public-rest"),
    "pricelabs": ("ratelette.pricelabs.current_state/v1", "pricelabs-readonly"),
}


def check_provider_preflight(
    *,
    nowistay_state: dict[str, Any],
    pricelabs_state: dict[str, Any],
    listing_id: str,
    pms: str,
    exact_dates: list[str],
    plan_currencies: dict[str, str],
    reference_date: date | str | None,
    max_evidence_age_days: int,
) -> dict[str, Any]:
    """Check normalized read-only provider snapshots for an exact pricing scope.

    This is local evidence validation only. It does not fetch providers or permit writes.
    """
    if max_evidence_age_days < 0:
        raise ValueError("max_evidence_age_days must be non-negative")
    reference = parse_reference_date(reference_date)
    cutoff = reference - timedelta(days=max_evidence_age_days)
    checks: list[dict[str, str]] = []
    blockers: list[str] = []
    observed_at: dict[str, str | None] = {}

    def check(code: str, ok: bool, message: str) -> None:
        checks.append({"code": code, "status": "passed" if ok else "blocked", "message": message})
        if not ok:
            blockers.append(code)

    for provider, state in (("nowistay", nowistay_state), ("pricelabs", pricelabs_state)):
        expected_schema, expected_source = PROVIDER_SPECS[provider]
        check(f"{provider}-schema", state.get("schema_version") == expected_schema, expected_schema)
        check(f"{provider}-listing", state.get("listing_id") == listing_id, "exact listing")
        check(f"{provider}-source", state.get("source") == expected_source, expected_source)
        errors = state.get("errors")
        check(f"{provider}-errors", isinstance(errors, list) and not errors, "no provider read errors")
        contract = state.get("provider_contract")
        check(
            f"{provider}-read-only",
            state.get("mode") == "read-only"
            and state.get("writes_enabled") is False
            and state.get("provider_writes_enabled") is False
            and isinstance(contract, dict)
            and contract.get("provider") == provider
            and contract.get("transport") == "https-rest"
            and contract.get("writes_enabled") is False
            and contract.get("generic_invocation_allowed") is False,
            "fixed read-only HTTPS provider contract",
        )
        observed_at[provider] = state.get("observed_at") if isinstance(state.get("observed_at"), str) else None
        check(
            f"{provider}-freshness",
            fresh_date(state.get("observed_at"), cutoff=cutoff, reference=reference),
            f"observed from {cutoff.isoformat()} through {reference.isoformat()}",
        )
        if provider == "pricelabs":
            check(f"{provider}-pms", state.get("pms") == pms, "exact PMS")

        items = state.get("items")
        check(f"{provider}-items", isinstance(items, list), "date rows present")
        if not isinstance(items, list):
            continue
        for stay_date in exact_dates:
            rows = [row for row in items if isinstance(row, dict) and row.get("stay_date") == stay_date]
            check(
                f"{provider}-date-{stay_date}",
                len(rows) == 1,
                "exactly one normalized row for this date",
            )
            if len(rows) != 1:
                continue
            row = rows[0]
            check(f"{provider}-row-listing-{stay_date}", row.get("listing_id") == listing_id, "exact row listing")
            check(f"{provider}-row-source-{stay_date}", row.get("source") == expected_source, "read-only row source")
            check(
                f"{provider}-row-freshness-{stay_date}",
                fresh_date(row.get("observed_at"), cutoff=cutoff, reference=reference),
                "fresh exact-date row",
            )
            expected_currency = str(plan_currencies.get(stay_date) or "").strip().upper()
            check(
                f"{provider}-currency-{stay_date}",
                bool(expected_currency) and str(row.get("currency") or "").strip().upper() == expected_currency,
                "plan currency matches provider row",
            )
            check(f"{provider}-price-{stay_date}", positive_price(row.get("price")), "positive finite price")
            if provider == "nowistay":
                check(
                    f"{provider}-available-{stay_date}",
                    row.get("available") is True,
                    "date explicitly open in Nowistay",
                )
            else:
                check(f"{provider}-row-pms-{stay_date}", row.get("pms") == pms, "exact row PMS")

    unique_blockers = sorted(set(blockers))
    return {
        "schema_version": PROVIDER_PREFLIGHT_SCHEMA,
        "ready": not unique_blockers,
        "blocking_codes": unique_blockers,
        "checks": checks,
        "observed_at": observed_at,
        "reference_date": reference.isoformat(),
        "max_evidence_age_days": max_evidence_age_days,
        "scope": {"listing_id": listing_id, "pms": pms, "dates": exact_dates},
    }


def fresh_date(value: Any, *, cutoff: date, reference: date) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        observed = parse_datetime(value, "observed_at").date()
    except ValueError:
        return False
    return cutoff <= observed <= reference


def positive_price(value: Any) -> bool:
    try:
        price = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return False
    return price.is_finite() and price > 0
