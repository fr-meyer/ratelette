import tempfile
import unittest
from pathlib import Path

from ratelette.evidence.workspace import load_local_evidence_bundle
from ratelette.trust import (
    ISSUE_CURRENCY_MISMATCH,
    ISSUE_LISTING_MISMATCH,
    ISSUE_STALE_CURRENT_PRICES,
    STATUS_NOT_REVIEWABLE,
    STATUS_REVIEWABLE,
    build_evidence_trust_report,
    render_evidence_trust_text,
)
from tests.test_evidence_workspace import AIRBNB_TIPS_CSV, RANGES_CSV


def bundle_with(current_prices_csv, ranges_csv=RANGES_CSV, airbnb_csv=AIRBNB_TIPS_CSV):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    (root / "ranges.csv").write_text(ranges_csv, encoding="utf-8")
    (root / "current-prices.csv").write_text(current_prices_csv, encoding="utf-8")
    (root / "airbnb-tips.csv").write_text(airbnb_csv, encoding="utf-8")
    (root / "manifest.json").write_text(
        '{\n'
        '  "schema_version": "ratelette.evidence_workspace/v1",\n'
        '  "listing_id": "demo-listing",\n'
        '  "property_id": "demo-property",\n'
        '  "files": {\n'
        '    "ranges": ["ranges.csv"],\n'
        '    "current_prices": ["current-prices.csv"],\n'
        '    "airbnb_tips": ["airbnb-tips.csv"]\n'
        '  }\n'
        '}\n',
        encoding="utf-8",
    )
    bundle = load_local_evidence_bundle(root / "manifest.json")
    return tmp, bundle


class EvidenceTrustTests(unittest.TestCase):
    def test_fresh_bundle_is_reviewable(self):
        tmp, bundle = bundle_with(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,EUR,250,current,export:1,2026-06-20T10:00:00Z\n"
        )
        self.addCleanup(tmp.cleanup)

        report = build_evidence_trust_report(
            bundle,
            reference_date="2026-06-22",
            max_evidence_age_days=7,
        )

        self.assertEqual(report.status, STATUS_REVIEWABLE)
        self.assertTrue(report.reviewable)
        self.assertEqual(report.date_window["start"], "2026-12-24")
        self.assertEqual(report.currencies, ["EUR"])

    def test_stale_current_state_is_not_reviewable(self):
        tmp, bundle = bundle_with(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,EUR,250,current,export:1,2026-05-01T10:00:00Z\n"
        )
        self.addCleanup(tmp.cleanup)

        report = build_evidence_trust_report(
            bundle,
            reference_date="2026-06-22",
            max_evidence_age_days=7,
        )

        self.assertEqual(report.status, STATUS_NOT_REVIEWABLE)
        self.assertIn(ISSUE_STALE_CURRENT_PRICES, report.issues)

    def test_listing_mismatch_is_not_reviewable(self):
        tmp, bundle = bundle_with(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "other-listing,2026-12-24,EUR,250,current,export:1,2026-06-20T10:00:00Z\n"
        )
        self.addCleanup(tmp.cleanup)

        report = build_evidence_trust_report(bundle, reference_date="2026-06-22")

        self.assertFalse(report.reviewable)
        self.assertIn(ISSUE_LISTING_MISMATCH, report.issues)

    def test_currency_mismatch_is_not_reviewable(self):
        tmp, bundle = bundle_with(
            "listing_id,stay_date,currency,price,source,evidence_ref,observed_at\n"
            "demo-listing,2026-12-24,USD,250,current,export:1,2026-06-20T10:00:00Z\n"
        )
        self.addCleanup(tmp.cleanup)

        report = build_evidence_trust_report(bundle, reference_date="2026-06-22")

        self.assertIn(ISSUE_CURRENCY_MISMATCH, report.issues)
        self.assertIn("Status: not-reviewable", render_evidence_trust_text(report))


if __name__ == "__main__":
    unittest.main()
