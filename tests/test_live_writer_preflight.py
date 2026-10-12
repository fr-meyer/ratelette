import copy
from dataclasses import replace
import unittest
from datetime import datetime, timedelta, timezone

from ratelette.approval_ledger import plan_hash
from ratelette.connectors.pricelabs import PriceLabsCredentials
from ratelette.pricelabs_writer import (
    PriceLabsClearFinalPriceKeepMinMaxBatch,
    PriceLabsClearFinalPriceKeepMinMaxOverride,
    PriceLabsFixedOverride,
    PriceLabsLiveWriteGate,
    PriceLabsOverrideBatch,
    PriceLabsOverrideWriter,
    PriceLabsWriteDisabled,
)
from ratelette.provider_contracts import (
    NOWISTAY_REFRESH_CONTRACT,
    PRICELABS_REFRESH_CONTRACT,
)


class RecordingTransport:
    def __init__(self):
        self.calls = []

    def request(self, method, path, *, body, headers, timeout):
        self.calls.append((method, path, body))
        return 200, {"ok": True}


class SnapshotReader:
    def __init__(self, nowistay, pricelabs):
        self.nowistay = nowistay
        self.pricelabs = pricelabs
        self.calls = []

    def read_current_state(self, *, pms, listing_id, exact_dates):
        self.calls.append((pms, listing_id, exact_dates))
        return self.nowistay, self.pricelabs


class LiveWriterPreflightTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.observed = self.now.isoformat()
        self.batch = PriceLabsOverrideBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsFixedOverride(
                    date="2026-12-24",
                    price="280",
                    currency="EUR",
                    reason="approved tip",
                )
            ],
        )
        self.plan = {
            "id": "plan-1",
            "mode": "review-only",
            "writes_enabled": False,
            "approval_status": "reviewable",
            "approval_blockers": [],
            "changes": [{
                "listing_id": "demo-listing",
                "stay_date": "2026-12-24",
                "currency": "EUR",
                "after_price": "280",
                "airbnb_price_tip": "280",
            }],
        }
        self.plan_hash = plan_hash(self.plan)
        self.gate = PriceLabsLiveWriteGate(
            live_write_approved=True,
            approved_by="Example Owner",
            approval_reference=f"approval-ledger:{self.plan_hash}",
            approved_at="2026-06-23T00:00:00Z",
            plan_id="plan-1",
            plan_hash=self.plan_hash,
            execution_id="exec-1",
            after_snapshot_path="reports-private/after.json",
            exact_dates=["2026-12-24"],
        )
        self.report = {
            "schema_version": "ratelette.live_apply_gate/v1",
            "generated_at": self.observed,
            "mode": "live-gate",
            "live_apply_ready": True,
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider": "pricelabs",
            "pms": "channex",
            "blocking_codes": [],
            "scope": {"listing_id": "demo-listing", "dates": ["2026-12-24"]},
            "plan": {"id": "plan-1", "hash": self.plan_hash},
            "approval": {
                "approved": True,
                "entry": {
                    "plan_id": "plan-1",
                    "plan_hash": self.plan_hash,
                    "approver": "Example Owner",
                    "decision": "approved",
                    "decided_at": self.gate.approved_at.isoformat(),
                },
            },
            "provider_preflight": {
                "ready": True,
                "blocking_codes": [],
                "scope": {
                    "listing_id": "demo-listing",
                    "pms": "channex",
                    "dates": ["2026-12-24"],
                },
            },
            "after_snapshot": {"required": True, "path": "reports-private/after.json"},
        }
        self.nowistay = {
            "schema_version": "ratelette.nowistay.current_state/v1",
            "listing_id": "demo-listing",
            "source": "nowistay-public-rest",
            "observed_at": self.observed,
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": NOWISTAY_REFRESH_CONTRACT.as_dict(),
            "errors": [],
            "items": [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "source": "nowistay-public-rest",
                    "observed_at": self.observed,
                    "currency": "EUR",
                    "price": "250",
                    "available": True,
                }
            ],
        }
        self.pricelabs = {
            "schema_version": "ratelette.pricelabs.current_state/v1",
            "listing_id": "demo-listing",
            "pms": "channex",
            "source": "pricelabs-readonly",
            "mode": "read-only",
            "writes_enabled": False,
            "provider_writes_enabled": False,
            "provider_contract": PRICELABS_REFRESH_CONTRACT.as_dict(),
            "observed_at": self.observed,
            "errors": [],
            "items": [
                {
                    "listing_id": "demo-listing",
                    "stay_date": "2026-12-24",
                    "pms": "channex",
                    "source": "pricelabs-readonly",
                    "observed_at": self.observed,
                    "currency": "EUR",
                    "price": "250",
                }
            ],
        }
        self.transport = RecordingTransport()
        self.reader = SnapshotReader(self.nowistay, self.pricelabs)

    def writer(self, *, reader=True):
        return PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=self.transport,
            preflight_reader=self.reader if reader else None,
            writes_enabled=True,
        )

    def test_live_writer_blocks_without_report_or_reader_before_transport(self):
        with self.assertRaisesRegex(PriceLabsWriteDisabled, "ready gate report"):
            self.writer().add_or_update_overrides(self.batch, gate=self.gate)
        with self.assertRaisesRegex(PriceLabsWriteDisabled, "fresh dual-provider"):
            self.writer(reader=False).add_or_update_overrides(
                self.batch, gate=self.gate, live_gate_report=self.report, approved_plan=self.plan
            )
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.reader.calls, [])

    def test_live_writer_checks_fresh_sources_at_transport_boundary(self):
        result = self.writer().add_or_update_overrides(
            self.batch, gate=self.gate, live_gate_report=self.report, approved_plan=self.plan
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.reader.calls, [("channex", "demo-listing", ["2026-12-24"])])
        self.assertEqual(len(self.transport.calls), 1)

    def test_live_writer_rejects_mismatched_execution_report(self):
        for mutation in (
            lambda r: r["plan"].update(hash="other"),
            lambda r: r["scope"].update(listing_id="other"),
            lambda r: r["approval"]["entry"].update(approver="other"),
            lambda r: r["provider_preflight"].update(ready=False),
            lambda r: r["after_snapshot"].update(path="other"),
        ):
            with self.subTest(mutation=mutation):
                report = copy.deepcopy(self.report)
                mutation(report)
                with self.assertRaisesRegex(PriceLabsWriteDisabled, "does not match"):
                    self.writer().add_or_update_overrides(
                        self.batch, gate=self.gate, live_gate_report=report, approved_plan=self.plan
                    )
        self.assertEqual(self.reader.calls, [])
        self.assertEqual(self.transport.calls, [])

    def test_live_writer_rejects_stale_report_or_provider_state(self):
        stale = (self.now - timedelta(minutes=11)).isoformat()
        report = copy.deepcopy(self.report)
        report["generated_at"] = stale
        with self.assertRaisesRegex(PriceLabsWriteDisabled, "last 10 minutes"):
            self.writer().add_or_update_overrides(
                self.batch, gate=self.gate, live_gate_report=report, approved_plan=self.plan
            )
        self.nowistay["items"][0]["observed_at"] = stale
        with self.assertRaisesRegex(PriceLabsWriteDisabled, "last 10 minutes"):
            self.writer().add_or_update_overrides(
                self.batch, gate=self.gate, live_gate_report=self.report, approved_plan=self.plan
            )
        self.assertEqual(self.transport.calls, [])

    def test_live_writer_rejects_closed_or_wrong_provider_scope(self):
        for field, value in (("available", False), ("currency", "USD")):
            with self.subTest(field=field):
                self.nowistay["items"][0][field] = value
                with self.assertRaisesRegex(PriceLabsWriteDisabled, "preflight blocked"):
                    self.writer().add_or_update_overrides(
                        self.batch, gate=self.gate, live_gate_report=self.report, approved_plan=self.plan
                    )
                self.nowistay["items"][0][field] = True if field == "available" else "EUR"
        self.assertEqual(self.transport.calls, [])

    def test_live_writer_rejects_noncanonical_provider_contracts(self):
        mutations = (
            lambda contract: contract.update(schema_version="untrusted/v1"),
            lambda contract: contract["allowed_operations"].append("listing.update"),
            lambda contract: contract["allowed_routes"].append("POST /v1/listings/update"),
            lambda contract: contract.update(unreviewed_extension=True),
        )
        for provider in (self.nowistay, self.pricelabs):
            original = copy.deepcopy(provider["provider_contract"])
            for mutation in mutations:
                with self.subTest(provider=provider["source"], mutation=mutation):
                    provider["provider_contract"] = copy.deepcopy(original)
                    mutation(provider["provider_contract"])
                    with self.assertRaisesRegex(PriceLabsWriteDisabled, "preflight blocked"):
                        self.writer().add_or_update_overrides(
                            self.batch,
                            gate=self.gate,
                            live_gate_report=self.report,
                            approved_plan=self.plan,
                        )
            provider["provider_contract"] = original
        self.assertEqual(self.transport.calls, [])

    def test_live_writer_rejects_changed_approved_value(self):
        changed_batch = PriceLabsOverrideBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsFixedOverride(
                    date="2026-12-24", price="281", currency="EUR", reason="changed"
                )
            ],
        )
        with self.assertRaisesRegex(PriceLabsWriteDisabled, "approved final price"):
            self.writer().add_or_update_overrides(
                changed_batch,
                gate=self.gate,
                live_gate_report=self.report,
                approved_plan=self.plan,
            )
        self.assertEqual(self.reader.calls, [])
        self.assertEqual(self.transport.calls, [])

    def test_minmax_live_writer_checks_plan_and_fresh_provider_before_transport(self):
        plan = copy.deepcopy(self.plan)
        plan["changes"][0].pop("airbnb_price_tip")
        plan["changes"][0]["local_min"] = "180"
        plan["changes"][0]["local_max"] = "320"
        digest = plan_hash(plan)
        gate = replace(
            self.gate,
            plan_hash=digest,
            approval_reference=f"approval-ledger:{digest}",
        )
        report = copy.deepcopy(self.report)
        report["plan"]["hash"] = digest
        report["approval"]["entry"]["plan_hash"] = digest
        batch = PriceLabsClearFinalPriceKeepMinMaxBatch(
            listing_id="demo-listing",
            pms="channex",
            overrides=[
                PriceLabsClearFinalPriceKeepMinMaxOverride(
                    date="2026-12-24",
                    currency="EUR",
                    min_price="180",
                    max_price="320",
                    reason="approved bounds",
                )
            ],
        )

        class OverrideReader:
            def overrides(self, *, pms, listing_id):
                return {"overrides": []}

        writer = PriceLabsOverrideWriter(
            PriceLabsCredentials(credential="test-secret"),
            transport=self.transport,
            preflight_reader=self.reader,
            live_reader=OverrideReader(),
            writes_enabled=True,
        )
        writer.clear_final_price_keep_minmax(
            batch,
            gate=gate,
            live_gate_report=report,
            approved_plan=plan,
        )
        self.assertEqual(len(self.reader.calls), 1)
        self.assertEqual(len(self.transport.calls), 1)
        self.assertNotIn("price", self.transport.calls[0][2]["overrides"][0])

        fixed_plan = copy.deepcopy(plan)
        fixed_plan["changes"][0]["airbnb_price_tip"] = "280"
        fixed_digest = plan_hash(fixed_plan)
        fixed_gate = replace(
            gate,
            plan_hash=fixed_digest,
            approval_reference=f"approval-ledger:{fixed_digest}",
        )
        fixed_report = copy.deepcopy(report)
        fixed_report["plan"]["hash"] = fixed_digest
        fixed_report["approval"]["entry"]["plan_hash"] = fixed_digest
        with self.assertRaisesRegex(PriceLabsWriteDisabled, "conflicts with approved fixed-price"):
            writer.clear_final_price_keep_minmax(
                batch,
                gate=fixed_gate,
                live_gate_report=fixed_report,
                approved_plan=fixed_plan,
            )
        self.assertEqual(len(self.transport.calls), 1)

    def test_fake_mode_rejects_arbitrary_even_marked_transport(self):
        class MarkedRecordingTransport(RecordingTransport):
            ratelette_local_fake = True

        for transport in (self.transport, MarkedRecordingTransport()):
            with self.subTest(transport=type(transport).__name__):
                with self.assertRaisesRegex(ValueError, "concrete local fake"):
                    PriceLabsOverrideWriter(
                        PriceLabsCredentials(credential="test-secret"),
                        transport=transport,
                        writes_enabled=True,
                        local_fake_mode=True,
                    )


if __name__ == "__main__":
    unittest.main()
