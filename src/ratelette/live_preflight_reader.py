from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ratelette.connectors.pricelabs import PriceLabsClient, PriceLabsError
from ratelette.nowistay_refresh import normalize_nowistay_current_state
from ratelette.pricelabs_refresh import fetch_pricelabs_live_refresh
from ratelette.ranges import parse_date


MAX_PREFLIGHT_DATES = 7
NOWISTAY_READONLY_SERVER = "ratelette-nowistay-readonly"
NOWISTAY_HELPER = "scripts/openclaw-nowistay-readonly-call.mjs"


class LivePreflightReadError(RuntimeError):
    """A required read-only provider observation could not be trusted."""


def run_nowistay_helper(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout_seconds: float,
) -> int:
    try:
        child = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise LivePreflightReadError("Nowistay read-only helper is unavailable") from exc
    try:
        return child.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        for stop_signal in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(child.pid, stop_signal)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=2)
                break
            except subprocess.TimeoutExpired:
                continue
        raise LivePreflightReadError("Nowistay read-only preflight timed out") from exc


class GcpLivePreflightReader:
    """Read exact-date provider state for PriceLabsOverrideWriter's live gate.

    The Nowistay helper is restricted to get_calendar_ari and to the scoped
    read-only MCP alias. PriceLabsClient enforces its own read-only route
    allowlist. No provider writes or permanent snapshot files are made here.
    """

    def __init__(
        self,
        *,
        pricelabs_client: PriceLabsClient,
        listing_id: str,
        pms: str,
        property_id: str,
        repo_root: str | Path,
        currency: str = "EUR",
        node_binary: str = "node",
        timeout_seconds: float = 60.0,
    ) -> None:
        if not listing_id.strip() or not pms.strip():
            raise ValueError("listing and PMS are required")
        if not property_id.isdecimal() or int(property_id) < 1:
            raise ValueError("Nowistay property ID must be a positive integer")
        if len(currency.strip()) != 3 or not currency.isalpha():
            raise ValueError("currency must be a three-letter code")
        if not node_binary.strip() or timeout_seconds <= 0:
            raise ValueError("Nowistay helper command and timeout are required")
        self.pricelabs_client = pricelabs_client
        self.listing_id = listing_id.strip()
        self.pms = pms.strip()
        self.property_id = property_id
        self.repo_root = Path(repo_root).expanduser().resolve()
        self.helper = self.repo_root / NOWISTAY_HELPER
        self.currency = currency.strip().upper()
        self.node_binary = node_binary
        self.timeout_seconds = timeout_seconds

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
        if not self.helper.is_file():
            raise LivePreflightReadError("Nowistay read-only helper is unavailable")

        nowistay_items: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="ratelette-live-preflight-") as temporary:
            for index, stay_date in enumerate(exact_dates):
                output_path = Path(temporary) / f"nowistay-{index}.json"
                params = {
                    "property_id": int(self.property_id),
                    "start_date": stay_date,
                    "end_date": stay_date,
                }
                command = [
                    self.node_binary,
                    str(self.helper),
                    "tool",
                    "get_calendar_ari",
                    json.dumps(params, separators=(",", ":")),
                    str(output_path),
                ]
                environment = os.environ.copy()
                environment["RATELETTE_NOWISTAY_MCP_SERVER"] = NOWISTAY_READONLY_SERVER
                try:
                    exit_code = run_nowistay_helper(
                        command,
                        cwd=self.repo_root,
                        environment=environment,
                        timeout_seconds=self.timeout_seconds,
                    )
                    if exit_code != 0:
                        raise LivePreflightReadError("Nowistay read-only preflight failed")
                    if output_path.stat().st_size > 2_000_000:
                        raise LivePreflightReadError("Nowistay preflight response exceeds limit")
                    payload = json.loads(output_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    raise LivePreflightReadError("Nowistay read-only preflight unavailable") from exc
                if not isinstance(payload, dict) or payload.get("isError") is True:
                    raise LivePreflightReadError("Nowistay read-only preflight returned an error")
                observed_at = datetime.now(timezone.utc)
                try:
                    normalized = normalize_nowistay_current_state(
                        payload,
                        listing_id=self.listing_id,
                        property_id=self.property_id,
                        observed_at=observed_at,
                        default_currency=self.currency,
                        source="nowistay-readonly",
                        evidence_ref="nowistay-mcp:get_calendar_ari",
                    )
                except (TypeError, ValueError, KeyError) as exc:
                    raise LivePreflightReadError("Nowistay preflight response is invalid") from exc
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
            "source": "nowistay-readonly",
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "errors": [],
            "items": nowistay_items,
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
        date_set = set(exact_dates)
        pricelabs_state["items"] = [
            row for row in pricelabs_state["items"] if row["stay_date"] in date_set
        ]
        for stay_date in exact_dates:
            if sum(row["stay_date"] == stay_date for row in pricelabs_state["items"]) != 1:
                raise LivePreflightReadError("PriceLabs exact-date preflight is incomplete")
        return nowistay_state, pricelabs_state
