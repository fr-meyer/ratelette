import json
import tempfile
import unittest
from pathlib import Path

from ratelette.evidence.workspace import (
    EVIDENCE_WORKSPACE_SCHEMA,
    EvidenceWorkspaceError,
    load_evidence_workspace_manifest,
    load_local_evidence_bundle,
)


RANGES_CSV = (
    "listing_id,stay_date,currency,local_min,target,local_max,source,evidence_ref,evidence_observed_at,valid_from,valid_to,note\n"
    "demo-listing,2026-12-24,EUR,180,240,320,manual,review:1,2026-06-20T09:00:00Z,,,holiday\n"
)

CURRENT_PRICES_CSV = (
    "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
    "demo-listing,2026-12-24,EUR,250,pricelabs-export,export:1,2026-06-20T10:00:00Z\n"
)

AIRBNB_TIPS_CSV = (
    "date,price_tip,currency,captured_at,screenshot_ref,note\n"
    "2026-12-24,255,EUR,2026-06-20T11:00:00Z,screenshots/demo.png,inside range\n"
)

BOOKING_HISTORY_CSV = (
    "listing_id,stay_date,occupancy_status,currency,adr,revenue,nights,source,evidence_ref,observed_at,channel,booking_ref,note\n"
    "demo-listing,2026-12-24,booked,EUR,240,,1,fixture,history:1,2026-06-20T12:00:00Z,airbnb,booking-1,holiday\n"
)


class EvidenceWorkspaceTests(unittest.TestCase):
    def write_bundle(self, root: Path):
        (root / "ranges.csv").write_text(RANGES_CSV, encoding="utf-8")
        (root / "current-prices.csv").write_text(CURRENT_PRICES_CSV, encoding="utf-8")
        (root / "airbnb-tips.csv").write_text(AIRBNB_TIPS_CSV, encoding="utf-8")
        (root / "booking-history.csv").write_text(BOOKING_HISTORY_CSV, encoding="utf-8")
        manifest = {
            "schema_version": EVIDENCE_WORKSPACE_SCHEMA,
            "listing_id": "demo-listing",
            "property_id": "demo-property",
            "files": {
                "ranges": ["ranges.csv"],
                "current_prices": [{"path": "current-prices.csv"}],
                "airbnb_tips": ["airbnb-tips.csv"],
                "booking_history": ["booking-history.csv"],
            },
        }
        path = root / "manifest.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def test_load_manifest_resolves_relative_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_bundle(Path(tmp))

            manifest = load_evidence_workspace_manifest(manifest_path)

            self.assertEqual(manifest.listing_id, "demo-listing")
            self.assertEqual(len(manifest.ranges), 1)
            self.assertTrue(manifest.ranges[0].is_absolute())

    def test_load_local_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = self.write_bundle(Path(tmp))

            bundle = load_local_evidence_bundle(manifest_path, reference_date="2026-06-22")

            self.assertEqual(bundle.summary()["counts"]["ranges"], 1)
            self.assertEqual(bundle.summary()["counts"]["current_prices"], 1)
            self.assertEqual(bundle.summary()["counts"]["airbnb_tips"], 1)
            self.assertEqual(bundle.summary()["counts"]["booking_history"], 1)
            self.assertEqual(bundle.summarize_booking_history()["summary"]["booked_nights"], 1)

    def test_missing_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {
                "schema_version": EVIDENCE_WORKSPACE_SCHEMA,
                "listing_id": "demo-listing",
                "files": {"ranges": ["missing.csv"]},
            }
            manifest_path = root / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with self.assertRaises(EvidenceWorkspaceError):
                load_evidence_workspace_manifest(manifest_path)


if __name__ == "__main__":
    unittest.main()
