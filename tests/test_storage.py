import sqlite3
import tempfile
import unittest
from pathlib import Path

from ratelette.comparison import CurrentPrice
from ratelette.storage import (
    SCHEMA_VERSION,
    append_current_prices,
    append_price_history,
    append_price_history_jsonl,
    initialize,
    insert_snapshot,
    latest_price_history,
    latest_price_history_from_records,
    list_snapshots,
    load_price_history_jsonl,
    make_snapshot,
    make_price_history_record,
    snapshot_to_envelope,
)


class StorageTests(unittest.TestCase):
    def connect(self):
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        return connection

    def test_initialize_records_schema_version(self):
        connection = self.connect()

        initialize(connection)

        row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        self.assertEqual(row["value"], str(SCHEMA_VERSION))

    def test_insert_and_list_snapshot_round_trip(self):
        connection = self.connect()
        initialize(connection)
        snapshot = make_snapshot(
            source="fixture",
            property_id="demo-property",
            listing_id="demo-listing",
            currency="EUR",
            payload={"dates": [{"date": "2026-12-24", "price": 250}]},
            created_at="2026-06-22T00:00:00+00:00",
            snapshot_id="snapshot-1",
        )

        insert_snapshot(connection, snapshot)
        snapshots = list_snapshots(connection)

        self.assertEqual(snapshots, [snapshot])

    def test_snapshot_envelope_is_schema_versioned(self):
        snapshot = make_snapshot(source="fixture", payload={}, snapshot_id="snapshot-1")

        envelope = snapshot_to_envelope(snapshot)

        self.assertEqual(envelope["schema_version"], SCHEMA_VERSION)
        self.assertEqual(envelope["id"], "snapshot-1")
        self.assertEqual(envelope["payload"], {})

    def test_source_is_required(self):
        with self.assertRaises(ValueError):
            make_snapshot(source="", payload={})

    def test_append_price_history_and_lookup_latest(self):
        connection = self.connect()
        initialize(connection)

        first = make_price_history_record(
            history_id="history-1",
            listing_id="demo-listing",
            stay_date="2026-12-24",
            currency="EUR",
            price="250",
            source="fixture",
            evidence_ref="current:1",
            observed_at="2026-06-20T10:00:00Z",
            created_at="2026-06-20T10:01:00Z",
        )
        second = make_price_history_record(
            history_id="history-2",
            listing_id="demo-listing",
            stay_date="2026-12-24",
            currency="EUR",
            price="260.50",
            source="fixture",
            evidence_ref="current:2",
            observed_at="2026-06-21T10:00:00Z",
            created_at="2026-06-21T10:01:00Z",
            plan_id="plan-1",
            metadata={"pack": "review"},
        )

        append_price_history(connection, first)
        append_price_history(connection, second)

        latest = latest_price_history(
            connection,
            listing_id="demo-listing",
            stay_date="2026-12-24",
        )
        previous = latest_price_history(
            connection,
            listing_id="demo-listing",
            stay_date="2026-12-24",
            observed_before="2026-06-21T00:00:00Z",
        )

        self.assertEqual(latest.id, "history-2")
        self.assertEqual(str(latest.price), "260.50")
        self.assertEqual(latest.plan_id, "plan-1")
        self.assertEqual(latest.metadata["pack"], "review")
        self.assertEqual(previous.id, "history-1")

    def test_append_current_prices_records_plan_context(self):
        connection = self.connect()
        initialize(connection)
        current = CurrentPrice(
            listing_id="demo-listing",
            stay_date="2026-12-24",
            currency="EUR",
            price="250",
            source="nowistay-export",
            evidence_ref="nowistay:1",
            observed_at="2026-06-22T10:00:00Z",
        )

        records = append_current_prices(
            connection,
            [current],
            plan_id="plan-2",
            metadata={"source_pack": "pack-1"},
        )
        latest = latest_price_history(
            connection,
            listing_id="demo-listing",
            stay_date="2026-12-24",
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(latest.source, "nowistay-export")
        self.assertEqual(latest.evidence_ref, "nowistay:1")
        self.assertEqual(latest.plan_id, "plan-2")

    def test_latest_price_history_returns_none_for_missing_date(self):
        connection = self.connect()
        initialize(connection)

        latest = latest_price_history(
            connection,
            listing_id="demo-listing",
            stay_date="2026-12-24",
        )

        self.assertIsNone(latest)

    def test_price_history_jsonl_round_trip_and_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.jsonl"
            first = make_price_history_record(
                history_id="history-1",
                listing_id="demo-listing",
                stay_date="2026-12-24",
                currency="EUR",
                price="250",
                source="fixture",
                observed_at="2026-06-20T10:00:00Z",
                created_at="2026-06-20T10:01:00Z",
            )
            second = make_price_history_record(
                history_id="history-2",
                listing_id="demo-listing",
                stay_date="2026-12-24",
                currency="EUR",
                price="260",
                source="fixture",
                observed_at="2026-06-21T10:00:00Z",
                created_at="2026-06-21T10:01:00Z",
            )

            append_price_history_jsonl(path, first)
            append_price_history_jsonl(path, second)
            records = load_price_history_jsonl(path)

        latest = latest_price_history_from_records(
            records,
            listing_id="demo-listing",
            stay_date="2026-12-24",
        )
        previous = latest_price_history_from_records(
            records,
            listing_id="demo-listing",
            stay_date="2026-12-24",
            observed_before="2026-06-21T00:00:00Z",
        )

        self.assertEqual(latest.id, "history-2")
        self.assertEqual(previous.id, "history-1")


if __name__ == "__main__":
    unittest.main()
