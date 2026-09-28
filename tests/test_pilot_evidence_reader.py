"""Synthetic private evidence loading; no provider access."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from ratelette.approval_ledger import plan_hash
from ratelette.evidence.workspace import EVIDENCE_WORKSPACE_SCHEMA
from ratelette.trust import build_evidence_trust_report
from ratelette.pilot_evidence_reader import (
    PilotEvidenceReadError, load_private_pilot_evidence_bundle,
)
from tests.test_evidence_workspace import (
    AIRBNB_TIPS_CSV, BOOKING_HISTORY_CSV, CURRENT_PRICES_CSV, RANGES_CSV,
)


class PilotEvidenceReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ratelette-private-evidence-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "private"
        self.root.mkdir(mode=0o700)
        self.payloads = {
            "ranges.csv": RANGES_CSV.encode(),
            "prices.csv": CURRENT_PRICES_CSV.encode(),
            "tips.csv": AIRBNB_TIPS_CSV.encode(),
            "bookings.csv": BOOKING_HISTORY_CSV.encode(),
        }
        self.manifest = {
            "schema_version": EVIDENCE_WORKSPACE_SCHEMA,
            "listing_id": "demo-listing",
            "property_id": "demo-property",
            "files": {
                "ranges": ["ranges.csv"],
                "current_prices": ["prices.csv"],
                "airbnb_tips": ["tips.csv"],
                "booking_history": ["bookings.csv"],
            },
        }
        self.write()

    def write(self):
        for name, raw in self.payloads.items():
            path = self.root / name
            path.write_bytes(raw)
            path.chmod(0o600)
        path = self.root / "manifest.json"
        path.write_text(json.dumps(self.manifest), encoding="utf-8")
        path.chmod(0o600)

    def load(self, **changed):
        args = {
            "root": self.root,
            "manifest_file": "manifest.json",
            "expected_manifest_hash": plan_hash(self.manifest),
            "expected_file_hashes": {
                name: hashlib.sha256(raw).hexdigest()
                for name, raw in self.payloads.items()
            },
            "expected_listing_id": "demo-listing",
            "expected_property_id": "demo-property",
        }
        args.update(changed)
        return load_private_pilot_evidence_bundle(**args)

    def test_exact_private_bundle_is_frozen_and_has_no_send_authority(self):
        snapshot = self.load()
        bundle = snapshot.bundle()
        self.assertEqual(bundle.summary()["counts"], {
            "ranges": 1, "current_prices": 1,
            "airbnb_tips": 1, "booking_history": 1,
        })
        self.assertFalse(snapshot.writes_enabled)
        self.assertFalse(snapshot.provider_writes_enabled)
        self.assertTrue(build_evidence_trust_report(
            bundle, reference_date="2026-06-20", max_evidence_age_days=0,
        ).reviewable)
        bundle.ranges.clear()
        self.assertEqual(len(snapshot.bundle().ranges), 1)
        self.payloads["ranges.csv"] = b"changed"
        self.write()
        self.assertEqual(len(snapshot.bundle().ranges), 1)

    def test_wrong_scope_manifest_or_file_hash_blocks(self):
        with self.assertRaises(PilotEvidenceReadError):
            self.load(expected_listing_id="another")
        with self.assertRaises(PilotEvidenceReadError):
            self.load(expected_manifest_hash="0" * 64)
        wrong = {name: hashlib.sha256(raw).hexdigest()
                 for name, raw in self.payloads.items()}
        wrong["ranges.csv"] = "0" * 64
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-hash-mismatch$"):
            self.load(expected_file_hashes=wrong)
        wrong.pop("ranges.csv")
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-reference-invalid$"):
            self.load(expected_file_hashes=wrong)

    def test_manifest_paths_duplicates_and_private_files_block(self):
        self.manifest["files"]["ranges"] = ["../ranges.csv"]
        self.write()
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-reference-invalid$"):
            self.load()
        self.manifest["files"]["ranges"] = ["ranges.csv", "ranges.csv"]
        self.write()
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-manifest-invalid$"):
            self.load()
        self.manifest["files"]["ranges"] = ["ranges.csv"]
        self.write()
        path = self.root / "ranges.csv"
        path.chmod(0o644)
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-file-unsafe$"):
            self.load()

    def test_linked_file_and_duplicate_manifest_key_block(self):
        original = self.root / "ranges.csv"
        other = Path(self.tmp.name) / "other.csv"
        other.write_bytes(original.read_bytes())
        other.chmod(0o600)
        original.unlink()
        original.symlink_to(other)
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-file-unsafe$"):
            self.load()
        original.unlink()
        original.write_bytes(other.read_bytes())
        original.chmod(0o600)
        (self.root / "manifest.json").write_text(
            '{"listing_id":"one","listing_id":"two"}', encoding="utf-8")
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-manifest-invalid$"):
            self.load()

    def test_hash_pinned_but_malformed_csv_blocks_safely(self):
        self.payloads["ranges.csv"] = b"bad,header\ninvalid\n"
        self.write()
        with self.assertRaisesRegex(PilotEvidenceReadError, "^evidence-content-invalid$"):
            self.load()


if __name__ == "__main__":
    unittest.main()
