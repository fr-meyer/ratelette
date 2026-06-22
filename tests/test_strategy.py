import json
import tempfile
import unittest
from pathlib import Path

from ratelette.ranges import PriceRange
from ratelette.strategy import (
    apply_strategy_to_ranges,
    load_strategy_config_file,
    render_strategy_ranges_json,
    render_strategy_ranges_text,
    strategy_config_from_mapping,
)


def sample_range() -> PriceRange:
    return PriceRange(
        listing_id="demo-listing",
        stay_date="2026-12-24",
        currency="EUR",
        local_min="200",
        target="250",
        local_max="300",
        source="generated-evidence-v1",
        evidence_ref="generated:1",
        evidence_observed_at="2026-06-22T10:00:00Z",
        note="generated",
    )


class StrategyTests(unittest.TestCase):
    def test_event_window_and_owner_constraints_adjust_ranges(self):
        config = strategy_config_from_mapping(
            {
                "schema_version": "ratelette.strategy/v1",
                "event_windows": [
                    {
                        "name": "christmas-market",
                        "start_date": "2026-11-20",
                        "end_date": "2026-12-31",
                        "local_min_multiplier": "1.20",
                        "target_multiplier": "1.30",
                        "local_max_multiplier": "1.40",
                    }
                ],
                "cost_constraints": {
                    "minimum_price_by_currency": {"EUR": "220"},
                },
                "owner_constraints": {
                    "maximum_price_by_currency": {"EUR": "400"},
                },
            }
        )

        report = apply_strategy_to_ranges([sample_range()], config)

        self.assertEqual(len(report.ranges), 1)
        adjusted = report.ranges[0]
        self.assertEqual(str(adjusted.local_min), "240.00")
        self.assertEqual(str(adjusted.target), "325.00")
        self.assertEqual(str(adjusted.local_max), "400.00")
        self.assertEqual(adjusted.source, "strategy-adjusted-v1")
        self.assertIn("christmas-market", adjusted.note)

    def test_weekday_rule_matches_named_weekdays(self):
        config = strategy_config_from_mapping(
            {
                "schema_version": "ratelette.strategy/v1",
                "weekday_rules": [
                    {
                        "name": "weak-weekday",
                        "weekdays": ["thursday"],
                        "target_multiplier": "0.95",
                    }
                ],
            }
        )

        report = apply_strategy_to_ranges([sample_range()], config)

        self.assertEqual(str(report.ranges[0].target), "237.50")
        self.assertIn("weak-weekday", report.ranges[0].note)

    def test_conflicting_constraints_warn_and_keep_original_range(self):
        config = strategy_config_from_mapping(
            {
                "schema_version": "ratelette.strategy/v1",
                "cost_constraints": {
                    "minimum_price_by_currency": {"EUR": "500"},
                },
                "owner_constraints": {
                    "maximum_price_by_currency": {"EUR": "400"},
                },
            }
        )

        report = apply_strategy_to_ranges([sample_range()], config)

        self.assertEqual(str(report.ranges[0].target), "250")
        self.assertEqual(len(report.warnings), 1)
        self.assertIn("conflicting constraints", report.warnings[0].message)

    def test_load_strategy_config_file_and_renderers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "strategy.json"
            path.write_text(
                json.dumps(
                    {
                        "schema_version": "ratelette.strategy/v1",
                        "event_windows": [{"name": "event", "start_date": "2026-12-24", "end_date": "2026-12-24"}],
                    }
                ),
                encoding="utf-8",
            )

            config = load_strategy_config_file(path)

        report = apply_strategy_to_ranges([sample_range()], config)
        payload = json.loads(render_strategy_ranges_json(report))
        text = render_strategy_ranges_text(report)

        self.assertEqual(payload["schema_version"], "ratelette.strategy_ranges/v1")
        self.assertFalse(payload["writes_enabled"])
        self.assertIn("Writes enabled: no", text)

    def test_bad_schema_fails_closed(self):
        with self.assertRaises(ValueError):
            strategy_config_from_mapping({"schema_version": "wrong"})


if __name__ == "__main__":
    unittest.main()
