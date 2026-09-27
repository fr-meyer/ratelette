import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from ratelette.connectors.pricelabs import PriceLabsError
from ratelette.live_preflight_reader import GcpLivePreflightReader, LivePreflightReadError
from ratelette.provider_preflight import check_provider_preflight


DATES = ["2026-12-24", "2026-12-25"]


class RecordingPriceLabsClient:
    def __init__(self, dates=DATES):
        self.dates = dates
        self.calls = []

    def snapshot(self, *, pms, listing_id, reason=False, include_neighborhood=False):
        self.calls.append((pms, listing_id, reason, include_neighborhood))
        return {
            "listing_prices": {
                "data": [{
                    "id": listing_id,
                    "prices": [
                        {"date": day, "price": "190", "currency": "EUR"}
                        for day in self.dates
                    ],
                }]
            }
        }


class GcpLivePreflightReaderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo_root = Path(self.temporary.name)
        helper = self.repo_root / "scripts" / "openclaw-nowistay-readonly-call.mjs"
        helper.parent.mkdir()
        helper.write_text(
            """import json
import os
import pathlib
import sys

assert sys.argv[1:3] == ["tool", "get_calendar_ari"]
assert os.environ["RATELETTE_NOWISTAY_MCP_SERVER"] == "ratelette-nowistay-readonly"
args = json.loads(sys.argv[3])
assert args["start_date"] == args["end_date"]
with (pathlib.Path.cwd() / "calls.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\\n")
mode = os.environ.get("PREFLIGHT_TEST_MODE")
if mode == "sleep":
    import time
    time.sleep(3)
if mode == "error":
    payload = {"isError": True, "content": [{"text": "private provider error"}]}
elif mode == "wrong-date":
    payload = {"days": [{"date": "2026-12-31", "price": "180", "currency": "EUR", "available": True}]}
else:
    payload = {"days": [{"date": args["start_date"], "price": "180", "currency": "EUR", "available": True}]}
pathlib.Path(sys.argv[4]).write_text(json.dumps(payload))
""",
            encoding="utf-8",
        )
        self.client = RecordingPriceLabsClient()
        self.reader = GcpLivePreflightReader(
            pricelabs_client=self.client,
            listing_id="demo-listing",
            pms="channex",
            property_id="987654",
            repo_root=self.repo_root,
            node_binary=sys.executable,
        )

    def test_exact_date_reads_feed_existing_live_preflight(self):
        nowistay, pricelabs = self.reader.read_current_state(
            pms="channex", listing_id="demo-listing", exact_dates=DATES
        )
        self.assertEqual([row["stay_date"] for row in nowistay["items"]], DATES)
        self.assertEqual([row["stay_date"] for row in pricelabs["items"]], DATES)
        self.assertNotIn("snapshot", pricelabs)
        self.assertEqual(self.client.calls, [("channex", "demo-listing", False, False)])
        calls = [
            json.loads(line)
            for line in (self.repo_root / "calls.jsonl").read_text().splitlines()
        ]
        self.assertEqual(
            calls,
            [
                {"property_id": 987654, "start_date": day, "end_date": day}
                for day in DATES
            ],
        )
        self.assertTrue(
            check_provider_preflight(
                nowistay_state=nowistay,
                pricelabs_state=pricelabs,
                listing_id="demo-listing",
                pms="channex",
                exact_dates=DATES,
                plan_currencies={day: "EUR" for day in DATES},
                reference_date=datetime.now(timezone.utc).date(),
                max_evidence_age_days=0,
            )["ready"]
        )

    def test_scope_and_duplicate_dates_block_before_provider_calls(self):
        for listing, pms, dates in (
            ("other", "channex", DATES),
            ("demo-listing", "other", DATES),
            ("demo-listing", "channex", DATES * 4),
            ("demo-listing", "channex", [DATES[0], DATES[0]]),
            ("demo-listing", "channex", ["bad-date"]),
        ):
            with self.subTest(listing=listing, pms=pms, dates=dates):
                with self.assertRaises(LivePreflightReadError):
                    self.reader.read_current_state(
                        pms=pms, listing_id=listing, exact_dates=dates
                    )
        self.assertEqual(self.client.calls, [])
        self.assertFalse((self.repo_root / "calls.jsonl").exists())

    def test_nowistay_tool_error_and_wrong_date_fail_closed(self):
        for mode in ("error", "wrong-date"):
            with self.subTest(mode=mode), patch.dict(os.environ, {"PREFLIGHT_TEST_MODE": mode}):
                with self.assertRaises(LivePreflightReadError) as failure:
                    self.reader.read_current_state(
                        pms="channex",
                        listing_id="demo-listing",
                        exact_dates=[DATES[0]],
                    )
                self.assertNotIn("private provider error", str(failure.exception))
        self.assertEqual(self.client.calls, [])

    def test_nowistay_timeout_blocks_price_read(self):
        short_reader = GcpLivePreflightReader(
            pricelabs_client=self.client,
            listing_id="demo-listing",
            pms="channex",
            property_id="987654",
            repo_root=self.repo_root,
            node_binary=sys.executable,
            timeout_seconds=0.05,
        )
        with patch.dict(os.environ, {"PREFLIGHT_TEST_MODE": "sleep"}):
            with self.assertRaisesRegex(LivePreflightReadError, "timed out"):
                short_reader.read_current_state(
                    pms="channex",
                    listing_id="demo-listing",
                    exact_dates=[DATES[0]],
                )
        self.assertEqual(self.client.calls, [])

    def test_pricelabs_missing_date_fails_closed(self):
        self.client.dates = [DATES[0]]
        with self.assertRaisesRegex(LivePreflightReadError, "PriceLabs exact-date"):
            self.reader.read_current_state(
                pms="channex", listing_id="demo-listing", exact_dates=DATES
            )
        self.assertEqual(len(self.client.calls), 1)

    def test_pricelabs_provider_error_is_redacted(self):
        def fail_snapshot(**kwargs):
            raise PriceLabsError("private provider response")

        self.client.snapshot = fail_snapshot
        with self.assertRaises(LivePreflightReadError) as failure:
            self.reader.read_current_state(
                pms="channex", listing_id="demo-listing", exact_dates=[DATES[0]]
            )
        self.assertNotIn("private provider response", str(failure.exception))


if __name__ == "__main__":
    unittest.main()
