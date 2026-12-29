import csv
import io
import unittest

from ratelette.airbnb_capture import (
    AIRBNB_CAPTURE_WORKFLOW_SCHEMA,
    build_airbnb_capture_workflow,
    expand_capture_dates,
    render_airbnb_capture_csv,
)
from ratelette.evidence.airbnb import parse_price_tip_csv


class AirbnbCaptureTests(unittest.TestCase):
    def test_expands_explicit_dates_and_date_window(self):
        dates = expand_capture_dates(
            dates=["2026-12-24"],
            start_date="2026-12-25",
            end_date="2026-12-26",
        )

        self.assertEqual([item.isoformat() for item in dates], ["2026-12-24", "2026-12-25", "2026-12-26"])

    def test_builds_read_only_capture_workflow(self):
        workflow = build_airbnb_capture_workflow(
            listing_id="demo-listing",
            property_id="demo-property",
            observed_at="2026-06-22T10:00:00Z",
            start_date="2026-12-24",
            end_date="2026-12-25",
            screenshot_prefix="screenshots/demo",
        )

        payload = workflow.as_dict()
        self.assertEqual(payload["schema_version"], AIRBNB_CAPTURE_WORKFLOW_SCHEMA)
        self.assertFalse(payload["writes_enabled"])
        self.assertFalse(payload["capture_rules"]["browser_automation_enabled"])
        self.assertFalse(payload["capture_rules"]["provider_writes_enabled"])
        self.assertEqual(payload["summary"]["dates"], 2)
        self.assertEqual(payload["rows"][0]["screenshot_ref"], "screenshots/demo/2026-12-24.png")

    def test_capture_csv_is_price_tip_evidence_template(self):
        workflow = build_airbnb_capture_workflow(
            listing_id="demo-listing",
            observed_at="2026-06-22T10:00:00Z",
            dates=["2026-12-24"],
        )

        text = render_airbnb_capture_csv(workflow)
        rows = list(csv.DictReader(io.StringIO(text)))

        self.assertEqual(rows[0]["date"], "2026-12-24")
        self.assertEqual(rows[0]["price_tip"], "")
        parsed = parse_price_tip_csv(text)
        self.assertEqual(len(parsed), 1)
        self.assertIsNone(parsed[0].price_tip)

    def test_invalid_date_window_fails_closed(self):
        with self.assertRaises(ValueError):
            expand_capture_dates(start_date="2026-12-26", end_date="2026-12-24")


if __name__ == "__main__":
    unittest.main()
