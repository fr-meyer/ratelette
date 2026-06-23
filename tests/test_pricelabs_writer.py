import unittest

from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pricelabs_writer import (
    PriceLabsFixedOverride,
    PriceLabsLiveWriteGate,
    PriceLabsOverrideBatch,
    PriceLabsOverrideWriter,
    PriceLabsWriteDisabled,
    PriceLabsWriteValidationError,
    batch_from_plan_changes,
)


class FakeTransport:
    def __init__(self):
        self.calls = []

    def request(self, method, path, *, body, headers, timeout):
        self.calls.append(
            {
                "method": method,
                "path": path,
                "body": body,
                "headers": headers,
                "timeout": timeout,
            }
        )
        return 200, {"ok": True}


def valid_gate():
    return PriceLabsLiveWriteGate(
        live_write_approved=True,
        approved_by="Example Owner",
        approval_reference="approval-ledger:1",
        approved_at="2026-06-23T00:00:00Z",
        plan_id="plan-1",
        plan_hash="abc123",
        execution_id="exec-1",
        after_snapshot_path="reports-private/apply/after-snapshot.json",
        exact_dates=["2026-12-24"],
    )


class PriceLabsWriterTests(unittest.TestCase):
    def test_batch_from_plan_changes_builds_fixed_override_payload(self):
        batch = batch_from_plan_changes(
            listing_id="demo-listing",
            pms="channex",
            reason_prefix="Ratelette approved plan plan-1",
            changes=[
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "after_price": "280",
                    "currency": "eur",
                    "local_min": "180",
                    "local_max": "320",
                    "reason": "holiday demand",
                }
            ],
        )

        self.assertEqual(batch.path(), "/listings/demo-listing/overrides")
        self.assertEqual(
            batch.as_body(),
            {
                "pms": "channex",
                "update_children": False,
                "overrides": [
                    {
                        "date": "2026-12-24",
                        "price": "280",
                        "price_type": "fixed",
                        "currency": "EUR",
                        "min_price": 180,
                        "min_price_type": "fixed",
                        "max_price": 320,
                        "max_price_type": "fixed",
                        "reason": "Ratelette approved plan plan-1 - holiday demand",
                    }
                ],
            },
        )

    def test_fixed_override_can_omit_local_range_fields(self):
        override = PriceLabsFixedOverride(
            date="2026-12-24",
            price="280",
            currency="EUR",
            reason="demo",
        )

        self.assertEqual(
            override.as_dict(),
            {
                "date": "2026-12-24",
                "price": "280",
                "price_type": "fixed",
                "currency": "EUR",
                "reason": "demo",
            },
        )

    def test_fixed_override_validates_local_range(self):
        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsFixedOverride(
                date="2026-12-24",
                price="280",
                currency="EUR",
                reason="demo",
                min_price="320",
                max_price="180",
            )
        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsFixedOverride(
                date="2026-12-24",
                price="170",
                currency="EUR",
                reason="demo",
                min_price="180",
                max_price="320",
            )
        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsFixedOverride(
                date="2026-12-24",
                price="330",
                currency="EUR",
                reason="demo",
                min_price="180",
                max_price="320",
            )

    def test_batch_rejects_unsafe_scope(self):
        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsOverrideBatch(
                listing_id="demo-listing",
                pms="channex",
                update_children=True,
                overrides=[
                    PriceLabsFixedOverride(
                        date="2026-12-24",
                        price="280",
                        currency="EUR",
                        reason="demo",
                    )
                ],
            )

        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsOverrideBatch(
                listing_id="demo-listing",
                pms="channex",
                overrides=[
                    PriceLabsFixedOverride(
                        date=f"2026-12-{day:02d}",
                        price="280",
                        currency="EUR",
                        reason="demo",
                    )
                    for day in range(1, 9)
                ],
            )

    def test_writer_is_disabled_by_default_before_transport(self):
        transport = FakeTransport()
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
        )
        batch = PriceLabsOverrideBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsFixedOverride(
                    date="2026-12-24",
                    price="280",
                    currency="EUR",
                    reason="demo",
                )
            ],
        )

        with self.assertRaises(PriceLabsWriteDisabled):
            writer.add_or_update_overrides(batch, gate=valid_gate())

        self.assertEqual(transport.calls, [])

    def test_writer_requires_complete_live_gate(self):
        transport = FakeTransport()
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            writes_enabled=True,
        )
        batch = PriceLabsOverrideBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsFixedOverride(
                    date="2026-12-24",
                    price="280",
                    currency="EUR",
                    reason="demo",
                )
            ],
        )
        gate = PriceLabsLiveWriteGate(
            live_write_approved=False,
            approved_by="Example Owner",
            approval_reference="approval-ledger:1",
            approved_at="2026-06-23T00:00:00Z",
            plan_id="plan-1",
            plan_hash="abc123",
            execution_id="exec-1",
            after_snapshot_path="reports-private/apply/after-snapshot.json",
            exact_dates=["2026-12-24"],
        )

        with self.assertRaises(PriceLabsWriteDisabled):
            writer.add_or_update_overrides(batch, gate=gate)

        self.assertEqual(transport.calls, [])

    def test_writer_uses_fake_transport_only_when_enabled_and_gate_matches(self):
        transport = FakeTransport()
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            writes_enabled=True,
            timeout=5,
        )
        batch = PriceLabsOverrideBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsFixedOverride(
                    date="2026-12-24",
                    price="280",
                    currency="EUR",
                    reason="demo",
                )
            ],
        )

        result = writer.add_or_update_overrides(batch, gate=valid_gate())

        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.as_dict()["after_snapshot_required"])
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["path"], "/listings/demo-listing/overrides")
        self.assertEqual(call["body"]["overrides"][0]["price_type"], "fixed")
        self.assertEqual(call["headers"]["X-API-Key"], "test-secret")
        self.assertEqual(call["timeout"], 5)


if __name__ == "__main__":
    unittest.main()
