import unittest

from ratelette.connectors.nowistay import (
    DateWindow,
    NowistayClient,
    UnsafeNowistayOperation,
    assert_read_only_operation,
)


class RecordingTransport:
    def __init__(self):
        self.calls = []

    def call(self, operation, params):
        self.calls.append({"operation": operation, "params": params})
        return {"operation": operation}


class NowistayConnectorTests(unittest.TestCase):
    def test_allowlist_accepts_read_only_operations(self):
        for operation in (
            "property.get",
            "calendar.get",
            "rates.get",
            "reservations.list",
            "channel_settings.get",
        ):
            with self.subTest(operation=operation):
                assert_read_only_operation(operation)

    def test_allowlist_rejects_write_operations(self):
        for operation in (
            "calendar.update",
            "rates.update",
            "availability.set",
            "reservation.cancel",
        ):
            with self.subTest(operation=operation):
                with self.assertRaises(UnsafeNowistayOperation):
                    assert_read_only_operation(operation)

    def test_snapshot_uses_read_only_operations(self):
        transport = RecordingTransport()
        client = NowistayClient(transport)

        snapshot = client.snapshot(
            property_id="demo-property",
            window=DateWindow(start="2026-12-01", end="2026-12-16"),
        )

        self.assertEqual(snapshot["source"], "nowistay")
        self.assertEqual(snapshot["schema_version"], "ratelette.nowistay.snapshot/v1")
        self.assertEqual(
            [call["operation"] for call in transport.calls],
            [
                "property.get",
                "calendar.get",
                "rates.get",
                "reservations.list",
                "channel_settings.get",
            ],
        )

    def test_property_id_is_required(self):
        client = NowistayClient(RecordingTransport())

        with self.assertRaises(ValueError):
            client.property("")


if __name__ == "__main__":
    unittest.main()
