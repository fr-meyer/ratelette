"""Check a saved read-only review against independent scope, without provider access."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import stat
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ratelette.cli import write_new_private_text_file
from ratelette.connectors.nowistay import DateWindow, _validate_window
from ratelette.nowistay_refresh import normalize_nowistay_current_state
from ratelette.pilot_collection import _assert_pricelabs_raw_scope, _canonical, _digest, _loads
from ratelette.pricelabs_refresh import normalize_pricelabs_snapshot
from ratelette.provider_canary import CANARY_SCHEMA
from ratelette.provider_contracts import NOWISTAY_REFRESH_CONTRACT
from ratelette.ranges import parse_money
from ratelette.scheduler_requests import _read_owned_regular_file, _validate_scheduler_provider_output
from ratelette.six_month_review import (
    AirbnbTipState, build_six_month_review, iter_dates, local_range_from_mapping,
)

SCHEMA = "ratelette.review_receipt/v1"
_FILES = (
    "provider-canary.json", "pricelabs-state.json", "nowistay-state.json",
    "pricelabs-snapshot-result.json", "nowistay-snapshot-result.json",
    "review/six-month-review.json", "review/approval-package.json",
    "six-month-review-result.json", "summary.json",
)
_READ_ONLY = {"mode": "read-only", "writes_enabled": False, "provider_writes_enabled": False}


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("inconsistent review evidence")


def _equal(actual: Any, expected: Any) -> None:
    # JSON booleans must not compare equal to numeric counts, or vice versa.
    _require(_canonical(actual) == _canonical(expected))


def _stamp(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    _require(value.tzinfo is not None)
    return value


def _load_run(root: Path) -> tuple[dict, str]:
    for path in (root, root / "review"):
        info = path.lstat()
        _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    files, hashes = {}, {}
    for name in _FILES:
        path = root / name
        _require(not path.lstat().st_mode & 0o077)
        raw = _read_owned_regular_file(path, label="review artifact", max_bytes=8 * 1024 * 1024)
        files[name] = _loads(raw.decode("utf-8"))
        _require(isinstance(files[name], dict))
        hashes[name] = hashlib.sha256(raw).hexdigest()
    return files, _digest(hashes)


def _check_canary(canary: dict, scope: dict, start: str, generated: datetime) -> datetime:
    observed = _stamp(canary["observed_at"])
    _require(generated <= observed <= generated + timedelta(minutes=15))
    providers = {}
    for name in ("nowistay", "pricelabs"):
        stamp = canary["providers"][name]["observed_at"]
        _require(max(generated, observed - timedelta(minutes=5)) <= _stamp(stamp) <= observed)
        providers[name] = {**_READ_ONLY, "items": 1, "observed_at": stamp}
    _equal(canary, {
        **_READ_ONLY, **scope, "schema_version": CANARY_SCHEMA, "status": "passed",
        "observed_at": canary["observed_at"], "exact_dates": [start], "providers": providers,
    })
    return observed


def _review_price_group(snapshot, scope):
    # The review horizon also covers booked nights. Historical reports may
    # carry a numeric booked_price, which is never a sellable nightly price.
    # Check it separately without widening the live pilot's raw schema.
    scoped = copy.deepcopy(snapshot)
    payload = scoped["listing_prices"]
    groups = payload["data"] if isinstance(payload, dict) else payload
    _require(isinstance(groups, list) and len(groups) == 1)
    group = groups[0]
    _require(isinstance(group, dict))
    rows = group.get("prices", group.get("data"))
    _require(isinstance(rows, list))
    for row in rows:
        _require(isinstance(row, dict))
        if "booked_price" in row:
            amount = row.pop("booked_price")
            _require(type(amount) in (int, float) and 0 <= amount < float("inf"))
    checked, = _assert_pricelabs_raw_scope(scoped, **scope)
    return checked


def _check_states(files, scope, window, days, currency, generated, observed):
    plan = {"date_window": window, "targets": [{"stay_date": day} for day in days]}
    prices, calendar = files["pricelabs-state.json"], files["nowistay-state.json"]
    for name, state in (("pricelabs", prices), ("nowistay", calendar)):
        _validate_scheduler_provider_output(
            state, provider=name, execution_scope={**scope, "plan": plan},
        )
        # PriceLabs returns its entire horizon. Never infer coverage from the
        # first/last dates or count an override in place of a missing price.
        dates = [item["stay_date"] for item in state["items"]]
        _require(len(dates) == len(set(dates)))
        if name == "nowistay":
            _require(sorted(dates) == days)
        for item in state["items"]:
            _require(item["observed_at"] == state["observed_at"])
            if name == "nowistay":
                _require(type(item["available"]) is bool)
                minimum = item["min_stay"]
                _require(minimum is None or (type(minimum) is int and minimum >= 1))
                if item["price"] is None:
                    _require(item["currency"] is None)
                    continue
            price = parse_money(item["price"], "price")
            _require(item["currency"] == currency and price.is_finite() and price >= 0)
        result = files[f"{name}-snapshot-result.json"]
        _equal(result, {**{k: v for k, v in state.items() if k != "snapshot"}, "outputs": result["outputs"]})

    # The script labels PriceLabs with the run start, not a transport timestamp.
    _require(_stamp(prices["observed_at"]) == generated)
    snapshot = prices["snapshot"]
    group = _review_price_group(snapshot, scope)
    detail = snapshot["listing_detail"]
    if "listings" in detail:
        detail = detail["listings"][0]
    for row in (detail, group, snapshot["overrides"], *snapshot["overrides"]["overrides"]):
        _require(row.get("currency") in (None, currency))
    normalized = normalize_pricelabs_snapshot(
        snapshot, **scope, observed_at=generated, default_currency=currency,
        asserted_operations=["listing.get", "overrides.get", "listing_prices.get"],
    )
    _equal(prices, normalized.as_dict())

    receipt, = calendar["receipts"]
    completed = _stamp(receipt["completed_at"])
    _require(observed <= _stamp(receipt["started_at"]) <= completed <= observed + timedelta(minutes=15))
    _require(completed <= datetime.now(timezone.utc) + timedelta(seconds=30))
    _require(type(receipt["status"]) is int and receipt["status"] == 200)
    _require(re.fullmatch("[a-f0-9]{64}", receipt["response_sha256"]) is not None)
    normalized_calendar = normalize_nowistay_current_state(
        calendar["items"], listing_id=scope["listing_id"], property_id=scope["property_id"],
        observed_at=completed, default_currency=currency,
        source="nowistay-public-rest", evidence_ref="nowistay-public-rest:calendar",
    )
    _equal(calendar, {
        **normalized_calendar.as_dict(), **_READ_ONLY,
        "provider_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(), "receipts": [receipt],
    })


def _check_package(files, scope, window, days, currency, generated):
    review = files["review/six-month-review.json"]
    _require([row["stay_date"] for row in review["items"]] == days)
    ranges, tips = [], []
    for row in review["items"]:
        band = row["local_range"]
        if band is not None:
            _require(band["currency"] == currency)
            ranges.append(local_range_from_mapping(
                band, listing_id=scope["listing_id"], default_currency=currency,
                evidence_ref=band["evidence_ref"],
            ))
        evidence = [row["airbnb_tip"]] if row["airbnb_tip"] is not None else row.get("conflicting_tips", [])
        for tip in evidence:
            _require(tip["currency"] in (None, currency))
            tips.append(AirbnbTipState(
                stay_date=date.fromisoformat(tip["stay_date"]),
                price_tip=parse_money(tip["price_tip"], "tip"), currency=tip["currency"],
                evidence_ref=tip["evidence_ref"],
                captured_at=_stamp(tip["captured_at"]) if tip["captured_at"] else None,
            ))
    rebuilt = build_six_month_review(
        **scope, start_date=window["start"], end_date=window["end"], generated_at=generated,
        pricelabs_state=files["pricelabs-state.json"], nowistay_state=files["nowistay-state.json"],
        local_ranges=ranges, airbnb_tips=tips,
    )
    _equal(review, rebuilt.as_dict())
    approval = files["review/approval-package.json"]
    _equal(approval, rebuilt.approval_package())

    # Check recorded paths against one another, never open a path supplied
    # by a report. A restored copy may be at a different absolute location.
    result = files["six-month-review-result.json"]
    root = Path(result["outputs"]["review_json"]).parent.parent
    _require(root.is_absolute() and root.name and ".." not in root.parts)
    paths = {
        "review_json": str(root / "review/six-month-review.json"),
        "approval_package_json": str(root / "review/approval-package.json"),
        "markdown": str(root / "review/six-month-review.md"),
        "whatsapp_summary": str(root / "review/six-month-review-whatsapp.txt"),
    }
    _equal(result, {**review, "outputs": paths, "approval_package": {
        "schema_version": approval["schema_version"], "summary": approval["summary"],
        "path": paths["approval_package_json"],
    }})
    summary = files["summary.json"]
    recorded = Path(summary["provider_canary_path"]).parent
    # PriceLabs and the operator resolve the original parent. The shell
    # and Nowistay retain its alias, which may no longer exist on replay.
    calendar_root = Path(files["nowistay-snapshot-result.json"]["outputs"]["state"]).parent
    _require(calendar_root.is_absolute() and ".." not in calendar_root.parts)
    _require(recorded.name == root.name == calendar_root.name and ".." not in recorded.parts)
    if recorded.is_absolute():
        _require(recorded == calendar_root)
    else:
        _require(calendar_root.parts[-len(recorded.parts):] == recorded.parts)
    for name in ("pricelabs", "nowistay"):
        state_root = calendar_root if name == "nowistay" else root
        _equal(files[f"{name}-snapshot-result.json"]["outputs"], {
            "state": str(state_root / f"{name}-state.json"),
            "current_prices": str(root / "current-prices-pricelabs.csv") if name == "pricelabs" else None,
        })
    _equal(summary, {
        **_READ_ONLY, "window": window, "pms": scope["pms"],
        "review_summary": review["summary"], "approval_summary": approval["summary"],
        "provider_canary_path": str(recorded / "provider-canary.json"),
        "review_path": str(recorded / "review/six-month-review.json"),
        "approval_package_path": str(recorded / "review/approval-package.json"),
        "markdown_path": str(recorded / "review/six-month-review.md"),
        "whatsapp_summary_path": str(recorded / "review/six-month-review-whatsapp.txt"),
    })


def build_review_receipt(
    run_dir: Path, *, listing_id: str, property_id: str, pms: str, currency: str,
    start_date: str, end_date: str,
) -> dict[str, Any]:
    """Validate a private run and return only a redacted consistency receipt."""
    scope = {"listing_id": listing_id, "property_id": property_id, "pms": pms}
    _require(all(isinstance(value, str) and value.strip() for value in scope.values()))
    _require(re.fullmatch("[A-Z]{3}", currency) is not None)
    _require(re.fullmatch("[1-9][0-9]*", property_id) is not None)
    window = {"start": start_date, "end": end_date}
    start, end = _validate_window(DateWindow(**window))
    days = [day.isoformat() for day in iter_dates(start, end)]
    files, digest = _load_run(run_dir)
    generated = _stamp(files["review/six-month-review.json"]["generated_at"])
    _require(generated.astimezone(ZoneInfo("Asia/Seoul")).date() == start)
    observed = _check_canary(files["provider-canary.json"], scope, start_date, generated)
    _check_states(files, scope, window, days, currency, generated, observed)
    _check_package(files, scope, window, days, currency, generated)
    return {
        "schema_version": SCHEMA, "status": "artifacts-consistent", **_READ_ONLY,
        "window": window, "unique_review_dates": len(days),
        "providers": {
            name: {"unique_dates_in_window": len(days), "normalization_errors": 0}
            for name in ("pricelabs", "nowistay")
        },
        "scope_sha256": _digest({**scope, "currency": currency, "window": window}),
        "artifacts_sha256": digest, "canary_status": "passed",
        "provider_mutations_independently_verified": False,
        "live_pilot_authorized": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--listing", dest="listing_id", required=True)
    for name in ("property-id", "pms", "currency", "start-date", "end-date"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--output", type=Path)
    args = vars(parser.parse_args(argv))
    output = args.pop("output")
    try:
        text = json.dumps(build_review_receipt(**args), indent=2, sort_keys=True) + "\n"
        if output is None:
            sys.stdout.write(text)
        else:
            write_new_private_text_file(output, text)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError):
        print("Ratelette review evidence verification failed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
