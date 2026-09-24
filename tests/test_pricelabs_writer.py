import unittest

from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pricelabs_writer import (
    MINMAX_FLOOR_CLAMP_VERIFIED,
    MINMAX_READBACK_AMBIGUOUS,
    MINMAX_READBACK_VERIFIED,
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
    PriceLabsFixedOverride,
    PriceLabsLiveWriteGate,
    PriceLabsOverrideBatch,
    PriceLabsOverrideWriter,
    PriceLabsWriteDisabled,
    PriceLabsWriteValidationError,
    batch_from_plan_changes,
    classify_minmax_only_readback,
)


class FakeTransport:
    ratelette_local_fake = True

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


class FakeLiveOverrideReader:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def overrides(self, *, pms, listing_id):
        self.calls.append({"pms": pms, "listing_id": listing_id})
        return self.payload


def valid_gate(exact_dates=None):
    return PriceLabsLiveWriteGate(
        live_write_approved=True,
        approved_by="Example Owner",
        approval_reference="approval-ledger:1",
        approved_at="2026-06-23T00:00:00Z",
        plan_id="plan-1",
        plan_hash="abc123",
        execution_id="exec-1",
        after_snapshot_path="reports-private/apply/after-snapshot.json",
        exact_dates=exact_dates or ["2026-12-24"],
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
                    "airbnb_price_tip": "280",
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

    def test_batch_from_plan_changes_requires_tip_or_exception_for_fixed_price(self):
        with self.assertRaisesRegex(PriceLabsWriteValidationError, "fixed New Final Price"):
            batch_from_plan_changes(
                listing_id="demo-listing",
                pms="channex",
                reason_prefix="Ratelette approved plan plan-1",
                changes=[
                    {
                        "listing_id": "demo-listing",
                        "stay_date": "2026-12-24",
                        "after_price": "280",
                        "currency": "EUR",
                        "local_min": "180",
                        "local_max": "320",
                        "reason": "local floor only",
                    }
                ],
            )

    def test_batch_from_plan_changes_allows_explicit_owner_exception(self):
        batch = batch_from_plan_changes(
            listing_id="demo-listing",
            pms="channex",
            reason_prefix="Ratelette approved owner exception plan-1",
            changes=[
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "after_price": "280",
                    "currency": "EUR",
                    "local_min": "180",
                    "local_max": "320",
                    "owner_exception_for_fixed_final_price": True,
                    "reason": "explicit exception",
                }
            ],
        )

        self.assertEqual(batch.as_body()["overrides"][0]["price"], "280")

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

    def test_clear_final_price_payload_omits_price_and_price_type(self):
        override = PriceLabsClearFinalPriceKeepMinMaxOverride(
            date="2026-12-24",
            currency="eur",
            min_price="180",
            max_price="320",
            reason="no Airbnb tip; keep min/max only",
        )

        self.assertEqual(
            override.as_dict(),
            {
                "date": "2026-12-24",
                "currency": "EUR",
                "min_price": 180,
                "min_price_type": "fixed",
                "max_price": 320,
                "max_price_type": "fixed",
                "reason": "no Airbnb tip; keep min/max only",
            },
        )
        self.assertNotIn("price", override.as_dict())
        self.assertNotIn("price_type", override.as_dict())

    def test_clear_final_price_batch_rejects_unsafe_scope(self):
        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsClearFinalPriceKeepMinMaxBatch(
                listing_id="demo-listing",
                pms="channex",
                update_children=True,
                overrides=[
                    PriceLabsClearFinalPriceKeepMinMaxOverride(
                        date="2026-12-24",
                        currency="EUR",
                        min_price="180",
                        max_price="320",
                        reason="demo",
                    )
                ],
            )

        with self.assertRaises(PriceLabsWriteValidationError):
            PriceLabsClearFinalPriceKeepMinMaxBatch(
                listing_id="demo-listing",
                pms="channex",
                overrides=[
                    PriceLabsClearFinalPriceKeepMinMaxOverride(
                        date=f"2026-12-{day:02d}",
                        currency="EUR",
                        min_price="180",
                        max_price="320",
                        reason="demo",
                    )
                    for day in range(1, 9)
                ],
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
            local_fake_mode=True,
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
            local_fake_mode=True,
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

    def test_clear_final_price_writer_uses_live_gate_and_fake_transport(self):
        transport = FakeTransport()
        live_reader = FakeLiveOverrideReader(
            [
                {
                    "date": "2026-12-24",
                    "currency": "EUR",
                    "min_price": 180,
                    "max_price": 320,
                }
            ]
        )
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            live_reader=live_reader,
            writes_enabled=True,
            local_fake_mode=True,
            timeout=5,
        )
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                )
            ],
        )

        result = writer.clear_final_price_keep_minmax(
            batch,
            gate=valid_gate(),
        )

        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["path"], "/listings/demo-listing/overrides")
        self.assertEqual(
            call["body"],
            {
                "pms": "channex",
                "update_children": False,
                "overrides": [
                    {
                        "date": "2026-12-24",
                        "currency": "EUR",
                        "min_price": 180,
                        "min_price_type": "fixed",
                        "max_price": 320,
                        "max_price_type": "fixed",
                        "reason": "no Airbnb tip; keep min/max only",
                    }
                ],
            },
        )
        self.assertNotIn("price", call["body"]["overrides"][0])
        self.assertNotIn("price_type", call["body"]["overrides"][0])
        self.assertEqual(call["headers"]["X-API-Key"], "test-secret")
        self.assertEqual(call["timeout"], 5)
        self.assertEqual(live_reader.calls, [{"pms": "channex", "listing_id": "demo-listing"}])

    def test_clear_final_price_writer_requires_live_override_readback(self):
        transport = FakeTransport()
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            live_reader=FakeLiveOverrideReader(None),
            writes_enabled=True,
            local_fake_mode=True,
        )
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                )
            ],
        )

        with self.assertRaisesRegex(PriceLabsWriteValidationError, "fresh live PriceLabs override readback"):
            writer.clear_final_price_keep_minmax(batch, gate=valid_gate())

        self.assertEqual(transport.calls, [])

    def test_clear_final_price_writer_blocks_existing_fixed_final_override(self):
        transport = FakeTransport()
        live_reader = FakeLiveOverrideReader(
            {
                "overrides": [
                    {
                        "date": "2026-12-24",
                        "currency": "EUR",
                        "price": 280,
                        "price_type": "fixed",
                        "min_price": 180,
                        "max_price": 320,
                    }
                ]
            }
        )
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            live_reader=live_reader,
            writes_enabled=True,
            local_fake_mode=True,
        )
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                )
            ],
        )

        with self.assertRaisesRegex(PriceLabsWriteValidationError, "existing fixed final PriceLabs override"):
            writer.clear_final_price_keep_minmax(
                batch,
                gate=valid_gate(),
            )

        self.assertEqual(transport.calls, [])

    def test_clear_final_price_writer_does_not_treat_listing_price_rows_as_override_readback(self):
        transport = FakeTransport()
        live_reader = FakeLiveOverrideReader(
            {
                "items": [
                    {
                        "stay_date": "2026-12-24",
                        "currency": "EUR",
                        "price": 280,
                        "source": "pricelabs-readonly",
                        "reason": "listing price context, not override readback",
                    }
                ],
                "snapshot": {"overrides": {"overrides": [{"date": "2026-12-24", "min_price": 180, "max_price": 320}]}},
            }
        )
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            live_reader=live_reader,
            writes_enabled=True,
            local_fake_mode=True,
        )
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                )
            ],
        )

        writer.clear_final_price_keep_minmax(
            batch,
            gate=valid_gate(),
        )

        self.assertEqual(len(transport.calls), 1)

    def test_clear_final_price_writer_accepts_authoritative_empty_or_sparse_readback(self):
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                ),
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-25",
                    currency="EUR",
                    min_price="190",
                    max_price="330",
                    reason="no Airbnb tip; keep min/max only",
                ),
            ],
        )
        cases = (
            ("empty", {"overrides": []}),
            (
                "missing",
                {"overrides": [{"date": "2026-12-24", "min_price": 180, "max_price": 320}]},
            ),
        )

        for name, live_override_readback in cases:
            with self.subTest(name=name):
                transport = FakeTransport()
                live_reader = FakeLiveOverrideReader(live_override_readback)
                writer = PriceLabsOverrideWriter(
                    PriceLabsCredentials(credential="test-secret"),
                    transport=transport,
                    live_reader=live_reader,
                    writes_enabled=True,
                    local_fake_mode=True,
                )
                writer.clear_final_price_keep_minmax(
                    batch,
                    gate=valid_gate(["2026-12-24", "2026-12-25"]),
                )
                self.assertEqual(len(transport.calls), 1)
                self.assertEqual(live_reader.calls, [{"pms": "channex", "listing_id": "demo-listing"}])

    def test_clear_final_price_writer_rejects_duplicate_malformed_or_unrecognized_rows(self):
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                ),
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-25",
                    currency="EUR",
                    min_price="190",
                    max_price="330",
                    reason="no Airbnb tip; keep min/max only",
                ),
            ],
        )
        cases = (
            (
                "duplicate",
                {
                    "overrides": [
                        {"date": "2026-12-24", "min_price": 180, "max_price": 320},
                        {"date": "2026-12-24", "min_price": 180, "max_price": 320},
                        {"date": "2026-12-25", "min_price": 190, "max_price": 330},
                    ]
                },
                "duplicate dates 2026-12-24",
            ),
            (
                "unrecognized",
                {
                    "overrides": [
                        {"date": "2026-12-24", "currency": "EUR"},
                        {"date": "2026-12-25", "min_price": 190, "max_price": 330},
                    ]
                },
                "has no recognized override fields",
            ),
            (
                "malformed",
                {
                    "overrides": [
                        {"date": "2026-12-24", "min_price": 180, "max_price": 320},
                        {"date": "2026-12-25", "price": "not-money"},
                    ]
                },
                "is malformed",
            ),
        )

        for name, live_override_readback, expected_error in cases:
            with self.subTest(name=name):
                transport = FakeTransport()
                live_reader = FakeLiveOverrideReader(live_override_readback)
                writer = PriceLabsOverrideWriter(
                    PriceLabsCredentials(credential="test-secret"),
                    transport=transport,
                    live_reader=live_reader,
                    writes_enabled=True,
                    local_fake_mode=True,
                )
                with self.assertRaisesRegex(PriceLabsWriteValidationError, expected_error):
                    writer.clear_final_price_keep_minmax(
                        batch,
                        gate=valid_gate(["2026-12-24", "2026-12-25"]),
                    )
                self.assertEqual(transport.calls, [])
                self.assertEqual(live_reader.calls, [{"pms": "channex", "listing_id": "demo-listing"}])

    def test_clear_final_price_writer_blocks_final_price_with_unknown_price_type(self):
        transport = FakeTransport()
        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=transport,
            live_reader=FakeLiveOverrideReader(
                {
                    "overrides": [
                        {"date": "2026-12-24", "final_price": 280, "price_type": "new-provider-type"}
                    ]
                }
            ),
            writes_enabled=True,
            local_fake_mode=True,
        )
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="no Airbnb tip; keep min/max only",
                )
            ],
        )

        with self.assertRaisesRegex(PriceLabsWriteValidationError, "existing fixed final PriceLabs override"):
            writer.clear_final_price_keep_minmax(
                batch,
                gate=valid_gate(),
            )

        self.assertEqual(transport.calls, [])

    def test_minmax_readback_classifies_clean_minmax_only_state(self):
        classification = classify_minmax_only_readback(
            override_row={
                "date": "2026-11-26",
                "min_price": 235,
                "min_price_type": "fixed",
                "max_price": 535,
                "max_price_type": "fixed",
            },
            listing_price_row={"date": "2026-11-26", "price": 260},
        )

        self.assertEqual(classification.status, MINMAX_READBACK_VERIFIED)
        self.assertFalse(classification.is_failure)
        self.assertEqual(classification.as_dict()["min_price"], "235")
        self.assertIsNone(classification.price_type)

    def test_minmax_readback_classifies_verified_floor_clamp(self):
        classification = classify_minmax_only_readback(
            override_row={
                "date": "2026-11-26",
                "price": 235,
                "price_type": "fixed",
                "min_price": 235,
                "max_price": 535,
            },
            listing_price_row={"date": "2026-11-26", "price": 235},
            price_breakdown={
                "customized_price": 184,
                "min_price": 235,
                "max_price": 535,
                "listing_override": 235,
                "final": 235,
            },
        )

        self.assertEqual(classification.status, MINMAX_FLOOR_CLAMP_VERIFIED)
        self.assertFalse(classification.is_failure)
        self.assertEqual(classification.computed_price, 184)
        self.assertEqual(classification.final_price, 235)

    def test_minmax_readback_price_equal_to_min_without_breakdown_is_ambiguous_not_failure(self):
        classification = classify_minmax_only_readback(
            override_row={
                "date": "2026-11-26",
                "price": 235,
                "price_type": "fixed",
                "min_price": 235,
                "max_price": 535,
            },
            listing_price_row={"date": "2026-11-26", "price": 235},
        )

        self.assertEqual(classification.status, MINMAX_READBACK_AMBIGUOUS)
        self.assertFalse(classification.is_failure)
        self.assertIn("not enough", classification.reason)

    def test_minmax_readback_does_not_use_user_price_as_floor_clamp_proof(self):
        classification = classify_minmax_only_readback(
            override_row={
                "date": "2026-11-26",
                "price": 235,
                "price_type": "fixed",
                "min_price": 235,
                "max_price": 535,
            },
            listing_price_row={"date": "2026-11-26", "price": 235, "user_price": 184},
        )

        self.assertEqual(classification.status, MINMAX_READBACK_AMBIGUOUS)
        self.assertFalse(classification.is_failure)
        self.assertIsNone(classification.computed_price)


if __name__ == "__main__":
    unittest.main()
