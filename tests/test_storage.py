import sqlite3
import unittest

from ratelette.storage import (
    SCHEMA_VERSION,
    initialize,
    insert_snapshot,
    list_snapshots,
    make_snapshot,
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


if __name__ == "__main__":
    unittest.main()
