"""Fresh, read-only provider access proof before an audit or review."""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ratelette.cli import resolve_pricelabs_snapshot_credential, resolve_private_value
from ratelette.connectors.nowistay import NowistayClient, NowistayCredentials
from ratelette.connectors.pricelabs import PriceLabsClient, PriceLabsCredentials
from ratelette.live_preflight_reader import GcpLivePreflightReader
from ratelette.ranges import parse_date, parse_datetime

CANARY_SCHEMA = "ratelette.provider_access_canary/v1"
CANARY_FAILURE_EXIT = 78


def build_provider_canary(
    reader: Any, *, listing_id: str, pms: str, property_id: str,
    stay_date: str, currency: str = "EUR",
) -> dict[str, Any]:
    if parse_date(stay_date, "stay_date").isoformat() != stay_date:
        raise ValueError("canary date must be canonical")
    if (
        not isinstance(currency, str) or len(currency) != 3
        or not currency.isascii() or not currency.isalpha()
        or currency != currency.upper()
    ):
        raise ValueError("canary currency must be an uppercase three-letter code")
    nowistay, pricelabs = reader.read_current_state(
        pms=pms, listing_id=listing_id, exact_dates=[stay_date],
    )
    observed = datetime.now(timezone.utc)
    providers: dict[str, Any] = {}
    expected_contracts = {
        "nowistay": ("ratelette.nowistay.current_state/v1", "nowistay-public-rest"),
        "pricelabs": ("ratelette.pricelabs.current_state/v1", "pricelabs-readonly"),
    }
    for name, state in (("nowistay", nowistay), ("pricelabs", pricelabs)):
        expected_schema, expected_source = expected_contracts[name]
        contract = state.get("provider_contract") if isinstance(state, dict) else None
        if (
            not isinstance(state, dict)
            or state.get("schema_version") != expected_schema
            or state.get("source") != expected_source
            or state.get("listing_id") != listing_id
            or state.get("property_id") != property_id
            or state.get("mode") != "read-only"
            or state.get("writes_enabled") is not False
            or state.get("provider_writes_enabled") is not False
            or not isinstance(contract, dict)
            or contract.get("provider") != name
            or contract.get("transport") != "https-rest"
            or contract.get("writes_enabled") is not False
            or contract.get("generic_invocation_allowed") is not False
            or state.get("errors")
            or len(state.get("items", [])) != 1
        ):
            raise ValueError("canary provider scope, contract, or coverage failed")
        item = state["items"][0]
        if not isinstance(item, dict) or item.get("stay_date") != stay_date:
            raise ValueError("canary provider date failed")
        observed_currency = item.get("currency")
        if observed_currency not in (None, currency) or (
            name == "pricelabs" and observed_currency != currency
        ):
            raise ValueError("canary provider currency failed")
        timestamp = parse_datetime(state.get("observed_at"), "observed_at")
        if timestamp.tzinfo is None or not (
            observed - timedelta(minutes=5) <= timestamp <= observed + timedelta(seconds=30)
        ):
            raise ValueError("canary provider observation is not fresh")
        providers[name] = {
            "items": 1,
            "observed_at": timestamp.isoformat(),
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
        }
    return {
        "schema_version": CANARY_SCHEMA, "status": "passed", "mode": "read-only",
        "writes_enabled": False, "provider_writes_enabled": False,
        "listing_id": listing_id, "pms": pms, "property_id": property_id,
        "exact_dates": [stay_date], "observed_at": observed.isoformat(),
        "providers": providers,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listing", required=True)
    parser.add_argument("--pms", required=True)
    parser.add_argument("--property-id", required=True)
    parser.add_argument("--stay-date", required=True)
    parser.add_argument("--currency", default="EUR")
    parser.add_argument("--output", required=True)
    parser.add_argument("--nowistay-client-id-env", default="NOWISTAY_CLIENT_ID")
    parser.add_argument("--nowistay-client-secret-env", default="NOWISTAY_CLIENT_SECRET")
    parser.add_argument("--nowistay-client-id-file", default="")
    parser.add_argument("--nowistay-client-secret-file", default="")
    parser.add_argument("--pricelabs-api-key-env", default="PRICELABS_API_KEY")
    parser.add_argument("--pricelabs-api-key-file", default="")
    parser.add_argument("--pricelabs-auth-profile", default="")
    parser.add_argument("--pricelabs-auth-profiles-path", default="")
    parser.add_argument("--openclaw-config-path", default="")
    args = parser.parse_args(argv)
    try:
        # Credential-resolution diagnostics can contain private paths. Keep them private.
        credential = resolve_pricelabs_snapshot_credential(
            args, args.pricelabs_api_key_env, io.StringIO(),
        )
        if not credential:
            raise ValueError("PriceLabs credential unavailable")
        nowistay_client_id = resolve_private_value(
            label="Nowistay client ID",
            env_name=(args.nowistay_client_id_env or "").strip(),
            file_path=(args.nowistay_client_id_file or "").strip(),
            stderr=io.StringIO(),
        )
        nowistay_client_secret = resolve_private_value(
            label="Nowistay client secret",
            env_name=(args.nowistay_client_secret_env or "").strip(),
            file_path=(args.nowistay_client_secret_file or "").strip(),
            stderr=io.StringIO(),
        )
        if not nowistay_client_id or not nowistay_client_secret:
            raise ValueError("Nowistay credentials unavailable")
        reader = GcpLivePreflightReader(
            pricelabs_client=PriceLabsClient(PriceLabsCredentials(credential=credential)),
            nowistay_client=NowistayClient(
                NowistayCredentials(nowistay_client_id, nowistay_client_secret),
                allowed_property_ids={int(args.property_id)},
            ),
            listing_id=args.listing, pms=args.pms, property_id=args.property_id,
            currency=args.currency,
        )
        result = build_provider_canary(
            reader, listing_id=args.listing, pms=args.pms, property_id=args.property_id,
            stay_date=args.stay_date, currency=args.currency,
        )
        # Exclusive creation preserves older proof and refuses symlink replacement.
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(result, indent=2) + "\n")
    except (OSError, UnicodeError, RuntimeError, ValueError, TypeError, KeyError):
        print("Ratelette provider access check failed; review generation stopped.", file=sys.stderr)
        return CANARY_FAILURE_EXIT
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
