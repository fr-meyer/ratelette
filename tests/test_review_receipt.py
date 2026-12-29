import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from ratelette.nowistay_refresh import normalize_nowistay_current_state
from ratelette.pricelabs_refresh import normalize_pricelabs_snapshot
from ratelette.provider_contracts import NOWISTAY_REFRESH_CONTRACT
from ratelette.review_receipt import build_review_receipt, main
from ratelette.six_month_review import (
    AirbnbTipState, LocalRangeState, build_six_month_review, iter_dates,
    write_six_month_review_package,
)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 27, tzinfo=timezone.utc).astimezone(tz)


class ReviewReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.scope = dict(listing_id="private-listing", property_id="424242", pms="demo-pms")
        self.args = dict(**self.scope, currency="EUR", start_date="2026-10-25", end_date="2026-10-27")
        self.cli = ["--run-dir", str(self.root), "--listing", "private-listing",
                    "--property-id", "424242", "--pms", "demo-pms", "--currency", "EUR",
                    "--start-date", "2026-10-25", "--end-date", "2026-10-27"]
        clock = patch("ratelette.review_receipt.datetime", Clock)
        clock.start()
        self.addCleanup(clock.stop)
        self.run_fixture()

    def save(self, name, payload):
        path = self.root / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        path.chmod(0o600)

    def run_fixture(self):
        start, end = self.args["start_date"], self.args["end_date"]
        days = [day.isoformat() for day in iter_dates(date.fromisoformat(start), date.fromisoformat(end))]
        generated = "2026-10-25T10:00:00+09:00"
        observed = "2026-10-25T01:00:01+00:00"
        completed = "2026-10-25T01:00:04+00:00"
        flags = dict(mode="read-only", writes_enabled=False, provider_writes_enabled=False)
        self.save("provider-canary.json", {
            "schema_version": "ratelette.provider_access_canary/v1", "status": "passed",
            **self.scope, **flags, "observed_at": observed, "exact_dates": [start],
            "providers": {name: {**flags, "items": 1, "observed_at": observed}
                          for name in ("nowistay", "pricelabs")},
        })
        listing = {"id": self.scope["listing_id"], "pms": self.scope["pms"]}
        snapshot = {
            "schema_version": "ratelette.pricelabs.snapshot/v1", "source": "pricelabs",
            "listing": listing, "listing_detail": {**listing, "currency": "EUR"},
            "overrides": {"overrides": []},
            "listing_prices": {"data": [{**listing, "prices": [
                {"date": day, "price": 176, "currency": "EUR"} for day in days + ["2027-05-25"]
            ]}]},
        }
        prices = normalize_pricelabs_snapshot(
            snapshot, **self.scope, observed_at=generated,
            asserted_operations=["listing.get", "overrides.get", "listing_prices.get"],
        ).as_dict()
        calendar = normalize_nowistay_current_state(
            [{"date": day, "availability": 1, "rate": 176} for day in days[:-1]] +
            [{"date": days[-1], "availability": 0}],
            listing_id=self.scope["listing_id"], property_id=self.scope["property_id"],
            observed_at=completed, source="nowistay-public-rest", evidence_ref="nowistay-public-rest:calendar",
        ).as_dict()
        calendar.update(**flags, provider_contract=NOWISTAY_REFRESH_CONTRACT.as_dict(), receipts=[{
            "method": "GET", "route": "/public/v1/properties/424242/calendar",
            "status": 200, "started_at": observed, "completed_at": completed,
            "query": {"from": start, "to": end}, "response_sha256": "a" * 64,
        }])
        for provider, state in (("pricelabs", prices), ("nowistay", calendar)):
            name = f"{provider}-state.json"
            self.save(name, state)
            self.save(f"{provider}-snapshot-result.json", {
                **{k: v for k, v in state.items() if k != "snapshot"},
                "outputs": {"state": str(self.root / name), "current_prices":
                            str(self.root / "current-prices-pricelabs.csv") if provider == "pricelabs" else None},
            })
        review = build_six_month_review(
            **self.scope, start_date=start, end_date=end, generated_at=generated,
            pricelabs_state=prices, nowistay_state=calendar,
            local_ranges=[LocalRangeState("private-listing", date.fromisoformat(start), "EUR",
                                          Decimal(90), Decimal(120), Decimal(180), "private-range", "band")],
            airbnb_tips=[AirbnbTipState(date.fromisoformat(start), Decimal(125), "EUR", "private-tip")],
        )
        result = write_six_month_review_package(self.root / "review", review)
        (self.root / "review").chmod(0o700)
        for path in (self.root / "review").glob("*.json"):
            path.chmod(0o600)
        self.save("six-month-review-result.json", result)
        self.save("summary.json", {
            **flags, "window": result["window"], "pms": self.scope["pms"],
            "review_summary": result["summary"], "approval_summary": result["approval_package"]["summary"],
            "provider_canary_path": str(self.root / "provider-canary.json"),
            "review_path": result["outputs"]["review_json"],
            "approval_package_path": result["outputs"]["approval_package_json"],
            "markdown_path": result["outputs"]["markdown"],
            "whatsapp_summary_path": result["outputs"]["whatsapp_summary"],
        })

    def test_historical_183_day_window_rebuilds_without_network_or_disclosure(self):
        self.args["end_date"] = "2027-04-25"
        self.run_fixture()
        with patch("socket.socket.connect", side_effect=AssertionError("network access")):
            receipt = build_review_receipt(self.root, **self.args)
        self.assertEqual(receipt["unique_review_dates"], 183)
        for provider in ("nowistay", "pricelabs"):
            self.assertEqual(receipt["providers"][provider], {
                "unique_dates_in_window": 183, "normalization_errors": 0,
            })
        for flag in ("writes_enabled", "provider_writes_enabled",
                     "provider_mutations_independently_verified", "live_pilot_authorized"):
            self.assertIs(receipt[flag], False)
        for private in (*self.scope.values(), "private-range", "private-tip", str(self.root)):
            self.assertNotIn(private, json.dumps(receipt))
        self.assertEqual(build_review_receipt(self.root, **self.args), receipt)
        summary = self.root / "summary.json"
        summary.write_bytes(summary.read_bytes() + b"\n")
        self.assertNotEqual(build_review_receipt(self.root, **self.args)["artifacts_sha256"],
                            receipt["artifacts_sha256"])

    def test_historical_booked_price_never_replaces_the_nightly_rate(self):
        path = self.root / "pricelabs-state.json"
        state = json.loads(path.read_bytes())
        row = state["snapshot"]["listing_prices"]["data"][0]["prices"][0]
        for value in (True, -1, {"price": 199}, "199"):
            row["booked_price"] = value
            self.save(path, state)
            with self.subTest(value=value), self.assertRaises(ValueError):
                build_review_receipt(self.root, **self.args)
        row["booked_price"] = 199
        self.save(path, state)
        self.assertEqual(build_review_receipt(self.root, **self.args)["unique_review_dates"], 3)
        del row["price"]
        self.save(path, state)
        with self.assertRaises(ValueError):
            build_review_receipt(self.root, **self.args)

    def test_restored_run_preserves_alias_spelling_without_resolving_saved_paths(self):
        with tempfile.TemporaryDirectory() as work:
            alias = Path(work) / "alias"
            alias.symlink_to(self.root.parent, target_is_directory=True)
            original = alias / self.root.name
            for name in ("summary.json", "nowistay-snapshot-result.json"):
                path = self.root / name
                path.write_text(path.read_text().replace(str(self.root), str(original)))
            expected = build_review_receipt(original, **self.args)
            restored = Path(work) / "restored"
            shutil.copytree(self.root, restored)
            alias.unlink()
            self.assertEqual(build_review_receipt(restored, **self.args), expected)
            for name in ("summary.json", "nowistay-snapshot-result.json"):
                path = restored / name
                path.write_text(path.read_text().replace(str(original), str(alias / "other-run")))
            with self.assertRaises(ValueError):
                build_review_receipt(restored, **self.args)

    def test_validation_uses_independent_scope_and_window(self):
        for field, value in (("listing_id", "other"), ("property_id", "321"), ("pms", "other"),
                             ("currency", "USD"), ("start_date", "2026-10-26"), ("end_date", "2026-10-26")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                build_review_receipt(self.root, **{**self.args, field: value})

    def test_duplicate_or_missing_middle_day_invalidates_each_provider_and_review(self):
        for name in ("pricelabs-state.json", "nowistay-state.json", "review/six-month-review.json"):
            original = (self.root / name).read_bytes()
            for replacement in (None, "2026-10-25", "2026-11-26"):
                payload = json.loads(original)
                if replacement is None:
                    del payload["items"][1]
                else:
                    payload["items"][1]["stay_date"] = replacement
                self.save(name, payload)
                with self.subTest(name=name, day=replacement), self.assertRaises(ValueError):
                    build_review_receipt(self.root, **self.args)
            (self.root / name).write_bytes(original)

    def test_invalid_scope_time_receipts_summary_and_candidates_fail(self):
        for name, mutate in (
            ("provider-canary.json", lambda p: p["providers"]["nowistay"].update(items=True)),
            ("provider-canary.json", lambda p: p["providers"]["pricelabs"].update(writes_enabled=0)),
            ("provider-canary.json", lambda p: p.update(observed_at="2026-10-24T01:00:00+00:00")),
            ("provider-canary.json", lambda p: p["providers"]["nowistay"].update(observed_at="2026-10-25T00:59:59+00:00")),
            ("pricelabs-state.json", lambda p: p["snapshot"]["listing_detail"].update(id="other")),
            ("pricelabs-state.json", lambda p: p["snapshot"]["listing_prices"]["data"][0]["prices"][0].update(price=1)),
            ("nowistay-snapshot-result.json", lambda p: p.update(errors=["private"])),
            ("pricelabs-snapshot-result.json", lambda p: p.update(property_id="other")),
            ("summary.json", lambda p: p.update(provider_canary_path="/foreign/provider-canary.json")),
            ("summary.json", lambda p: p["review_summary"].update(total_dates=200)),
            ("review/approval-package.json", lambda p: p["candidates"][0].update(proposed_price="1")),
            ("review/six-month-review.json", lambda p: p["items"][0]["pricelabs"].update(effective_price="1")),
        ):
            original = (self.root / name).read_bytes()
            payload = json.loads(original)
            mutate(payload)
            self.save(name, payload)
            with self.subTest(name=name, mutation=mutate), self.assertRaises(ValueError):
                build_review_receipt(self.root, **self.args)
            (self.root / name).write_bytes(original)

    def test_matching_calendar_copies_still_require_valid_normalized_state_and_receipt(self):
        names = ("nowistay-state.json", "nowistay-snapshot-result.json")
        originals = {name: (self.root / name).read_bytes() for name in names}
        for mutate in (
            lambda p: p["receipts"][0].update(status=500),
            lambda p: p["receipts"][0]["query"].update(to="2027-01-01"),
            lambda p: p["items"][0].update(note="private"),
            lambda p: p["items"][0].update(price="-10"),
            lambda p: p["items"][0].update(available=None),
            lambda p: p["items"][0].update(min_stay=0),
            lambda p: p.update(errors=["private"]),
        ):
            for name in names:
                value = json.loads(originals[name])
                mutate(value)
                self.save(name, value)
            with self.subTest(mutation=mutate), self.assertRaises(ValueError):
                build_review_receipt(self.root, **self.args)

    def test_every_artifact_refuses_write_controls(self):
        for path in self.root.rglob("*.json"):
            original = path.read_bytes()
            for key in ("writes_enabled", "provider_writes_enabled"):
                self.save(path, {**json.loads(original), key: True})
                with self.subTest(name=path.name, field=key), self.assertRaises(ValueError):
                    build_review_receipt(self.root, **self.args)
            path.write_bytes(original)

    def test_cli_private_exclusive_output_and_redacted_errors(self):
        output = self.root / "receipt.json"
        args = self.cli + ["--output", str(output)]
        with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(main(args), 0)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            expected = output.read_bytes()
            self.assertEqual(main(args), 1)
            self.assertEqual(output.read_bytes(), expected)
            output.unlink()
            path = self.root / "summary.json"
            path.write_text('{"writes_enabled":true,' + path.read_text()[1:])
            self.assertEqual(main(args), 1)
            self.assertFalse(output.exists())
            path.unlink()
            path.symlink_to(self.root / "pricelabs-state.json")
            self.assertEqual(main(args), 1)
            self.assertFalse(output.exists())
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), "Ratelette review evidence verification failed.\n" * 3)


if __name__ == "__main__":
    unittest.main()
