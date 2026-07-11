import json
import tempfile
import unittest
from pathlib import Path

from ratelette.daily_workflow import (
    build_daily_workflow_plan,
    render_daily_workflow_json,
    render_daily_workflow_text,
    write_daily_workflow,
)


class DailyWorkflowTests(unittest.TestCase):
    def test_build_daily_workflow_plan_is_read_only(self):
        plan = build_daily_workflow_plan(
            listing_id="demo-listing",
            property_id="demo-property",
            work_dir="/tmp/ratelette-private",
            run_date="2026-06-22",
            observed_at="2026-06-22T10:00:00Z",
            evidence_manifest="/tmp/ratelette-private/manifest.json",
            strategy_config="/tmp/ratelette-private/strategy.json",
            pms="channex",
            pricelabs_api_key_env="RATELETTE_TEST_PRICELABS_KEY",
        )

        payload = plan.as_dict()

        self.assertFalse(payload["writes_enabled"])
        self.assertEqual(payload["schema_version"], "ratelette.daily_workflow/v1")
        self.assertEqual(payload["run_date"], "2026-06-22")
        self.assertEqual(len(payload["steps"]), 5)
        self.assertTrue(all(not step["provider_writes_enabled"] for step in payload["steps"]))
        self.assertIn("--property-id", payload["steps"][0]["command"])
        self.assertIn("RATELETTE_TEST_PRICELABS_KEY", payload["steps"][0]["command"])
        self.assertIn("--pricelabs-auth-profile", payload["steps"][0]["command"])
        self.assertIn("pricelabs:le-reubell", payload["steps"][0]["command"])

    def test_airbnb_window_must_be_non_negative(self):
        with self.assertRaises(ValueError):
            build_daily_workflow_plan(
                listing_id="demo-listing",
                work_dir="/tmp/ratelette-private",
                airbnb_window_days=-1,
            )

    def test_render_and_write_daily_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "workflow.json"
            plan = build_daily_workflow_plan(
                listing_id="demo-listing",
                work_dir=tmp,
                run_date="2026-06-22",
                observed_at="2026-06-22T10:00:00Z",
            )

            written = write_daily_workflow(output_path, plan)
            payload = json.loads(render_daily_workflow_json(plan))
            text = render_daily_workflow_text(plan)
            exists = output_path.is_file()

        self.assertEqual(written, output_path.resolve())
        self.assertEqual(payload["schema_version"], "ratelette.daily_workflow/v1")
        self.assertIn("Writes enabled: no", text)
        self.assertTrue(exists)


if __name__ == "__main__":
    unittest.main()
