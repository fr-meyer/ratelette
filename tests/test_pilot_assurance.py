"""Real local pilot storage, with synthetic provider transports and redacted inputs."""
import copy
import json
import subprocess
import sys
import unittest
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import test_pilot_after as support
from ratelette.approval_ledger import approval_entry_from_plan, plan_hash
from ratelette.pilot_archive import _digest
from ratelette.pilot_assurance import SCHEMA, assess_pilot_assurance
from ratelette.pilot_downstream_archive import (
    PilotDownstreamArchiveError, inspect_sealed_pilot_downstream, seal_supplied_pilot_downstream,
)
from ratelette.pilot_journal import PilotExecutionJournal


_RESTART = """
import json, socket, sys
from dataclasses import asdict
from ratelette.pilot_archive import PilotEvidenceArchive
from ratelette.pilot_assurance import assess_pilot_assurance
from ratelette.pilot_journal import PilotExecutionHandle, PilotExecutionJournal

def offline(*args):
    raise AssertionError("network forbidden")
socket.socket.connect = offline
for row in json.load(sys.stdin):
    journal = PilotExecutionJournal(row["journal"])
    handle = PilotExecutionHandle(**row["execution"])
    result = assess_pilot_assurance(
        archive=PilotEvidenceArchive(row["archive"]), journal=journal, execution=handle,
        observation=row.get("observation"), commit_hash=row.get("commit_hash"))
    print(json.dumps([journal.inspect(handle)["phase"], asdict(result)]))
"""


class PilotAssuranceTests(unittest.TestCase):
    def setUp(self):
        offline = patch("socket.socket.connect", side_effect=AssertionError("network forbidden"))
        offline.start()
        self.addCleanup(offline.stop)

    def prepare(self):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        day = datetime.now(timezone.utc).date() + timedelta(days=180)
        with patch("test_pilot_collection.DAY", day.isoformat()):
            return self.prepare_for_day(fixture, day)

    def prepare_for_day(self, fixture, day):
        run = fixture.fixture
        provider = run.fixture
        prices = provider.opener.responses["/listing_prices"]["data"][0]["prices"]
        override = provider.opener.responses["/listings/demo/overrides"]["overrides"][0]
        prices[0].update(date=day.isoformat(), price="180")
        prices[1].update(date=(day + timedelta(days=1)).isoformat())
        override.update(date=day.isoformat(), min_price=120, max_price=300)
        run.batch = replace(run.batch, overrides=[replace(run.batch.overrides[0], date=day.isoformat())])
        run.plan["changes"][0]["stay_date"] = day.isoformat()
        run.plan["pilot_scope"].update(exact_dates=run.batch.dates(), request_hash=_digest(
            {"method": "POST", "path": run.batch.path(), "body": run.batch.as_body()}))
        run.before = provider.collect("before")
        original = run.before.as_dict()
        scope = _digest(original["scope"])
        before_hash = _digest(original["override_state"])
        draft = {
            "draft_id_hash": _digest("draft"), "owner_hash": _digest("approved-writer"),
            "base_revision_hash": _digest("revision-a"), "scope_hash": scope,
            "request_hash": run.plan["pilot_scope"]["request_hash"],
            "before_override_hash": before_hash, "unpublished": True, "atomic_commit_or_discard": True,
        }
        terms = {
            "scope_hash": scope, "guests": 2, "nights": 3, "channel": "airbnb",
            "min_stay": 2, "restrictions_hash": _digest("terms"), "price_basis": "nightly",
        }
        run.plan["pilot_rollback_scope"] = {
            "policy": "restore-existing-minmax-only", "before_override_hash": before_hash,
        }
        run.plan["pilot_assurance_scope"] = {"draft_hash": _digest(draft), "guest_terms_hash": _digest(terms)}
        run.journal = PilotExecutionJournal(Path(run.tmp.name) / "assurance-journal")
        entry = approval_entry_from_plan(
            run.plan, approver="Synthetic", decision="approved",
            decided_at=datetime.now(timezone.utc).isoformat(), evidence_refs=["synthetic/before"],
        )
        gate = replace(run.gate, exact_dates=run.batch.dates(),
                       approved_at=entry.decided_at, plan_hash=plan_hash(run.plan),
                       approval_reference="approval-ledger:" + plan_hash(run.plan))
        run.handle = run.journal.reserve(
            batch=run.batch, gate=gate, approved_plan=run.plan, approval_entry=entry)
        fixture.seal()
        prices[0]["price"] = "190"
        override.update(min_price=130, max_price=305)
        provider.nowistay_opener.rate = 190
        fixture.capture()
        args = dict(archive=run.archive, journal=run.journal, execution=run.handle)
        run.archive.reserve_downstream_collection_attempt(journal=run.journal, execution=run.handle)
        downstream = seal_supplied_pilot_downstream(
            **args, pricelabs_followup=provider.collect("after"), nowistay_followup=provider.collect("after"))
        self.assertEqual(downstream.assessment_status, "matched-candidate-manual-review")
        commit = {"intent_hash": run.handle.intent_hash, "draft_hash": _digest(draft),
                  "owner_hash": draft["owner_hash"], "revision_hash": _digest("revision-b")}
        stamp = datetime.now(timezone.utc).isoformat()
        observation = {
            "schema_version": SCHEMA, "downstream_archive_hash": downstream.evidence_handle.record_hash,
            "draft": draft, "commit": commit,
            "current": {"scope_hash": scope, "min_price": "130", "max_price": "305",
                        "owner_hash": commit["owner_hash"], "revision_hash": commit["revision_hash"],
                        "observed_at": stamp},
            "guest": {"terms": terms, "bookable": True, "nightly_price": "190", "observed_at": stamp},
        }
        return {**args, "observation": observation, "commit_hash": _digest(commit)}

    def assert_manual(self, report):
        self.assertEqual(report["status"], "manual-review")
        self.assertIs(report["manual_review_required"], True)
        for flag in ("writes_enabled", "provider_writes_enabled", "publication_authorized",
                     "source_authentication_proven", "automatic_retry_allowed", "rollback_authorized",
                     "automatic_rollback_allowed", "live_pilot_complete", "automation_ready"):
            self.assertIs(report[flag], False)

    def test_consistent_observations_are_never_approval_or_proof(self):
        args = self.prepare()
        report = assess_pilot_assurance(**args)
        self.assertEqual(report.blocking_code, "independent-verification-required")
        self.assertFalse(report.hold_retained)
        self.assert_manual(asdict(report))
        args["observation"]["current"]["owner_hash"] = _digest("foreign")
        self.assertEqual(assess_pilot_assurance(**args).blocking_code, "owner-revision-conflict")

    def test_refusals_survive_two_fresh_processes_and_replacement_inputs(self):
        rows, expected, journals = [], [], {}
        for reason, change in (
            ("owner-revision-conflict", lambda p: p["current"].update(owner_hash=_digest("foreign"))),
            ("owner-revision-conflict", lambda p: p["current"].update(revision_hash=_digest("new"))),
            ("partial-reversal", lambda p: p["current"].update(min_price="120")),
            ("partial-reversal", lambda p: p["current"].update(max_price="300")),
            ("draft-ownership-unproven", lambda p: p["draft"].pop("owner_hash")),
            ("guest-terms-mismatch", lambda p: p["guest"]["terms"].update(guests=3)),
            ("guest-quote-mismatch", lambda p: p["guest"].update(nightly_price="180")),
            ("observation-time-invalid", lambda p: p["guest"].update(
                observed_at=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat())),
        ):
            args = self.prepare()
            journal = args["journal"].root
            journals[journal] = {f.name: f.read_bytes() for f in journal.iterdir()}
            rows.append({"archive": str(args["archive"].root), "journal": str(journal),
                         "execution": asdict(args["execution"]), "commit_hash": args["commit_hash"],
                         "observation": copy.deepcopy(args["observation"])})
            change(args["observation"])
            result = assess_pilot_assurance(**args)
            self.assertEqual(result.blocking_code, reason)
            self.assertTrue(result.hold_retained)
            self.assert_manual(asdict(result))
            expected.append(["accepted-unverified", asdict(result)])
            hold, = args["archive"].root.glob("assurance_hold_*")
            self.assertEqual(hold.stat().st_mode & 0o777, 0o600)
            for field in ("owner_hash", "revision_hash", "nightly_price", "guest_terms_hash", "request_hash"):
                self.assertNotIn(field, hold.read_text())
        # First restart has no new observations. The second offers a clean
        # replacement of each conflicting packet. Neither may remove a hold.
        for records in ([{k: v for k, v in row.items() if k != "observation"} for row in rows], rows):
            child = subprocess.run(
                [sys.executable, "-c", _RESTART], input=json.dumps(records), text=True,
                capture_output=True, timeout=60, check=True,
            )
            self.assertEqual([json.loads(line) for line in child.stdout.splitlines()], expected)
        for journal, before in journals.items():
            self.assertEqual({f.name: f.read_bytes() for f in journal.iterdir()}, before)

    def test_wrong_archive_or_commit_cannot_redefine_current_revision(self):
        args = self.prepare()
        packet = args["observation"]
        wrong = dict(packet, downstream_archive_hash=_digest("other"))
        result = assess_pilot_assurance(**{**args, "observation": wrong})
        self.assertEqual(result.blocking_code, "observation-unbound")
        self.assertFalse(result.hold_retained)
        packet["commit"]["revision_hash"] = packet["current"]["revision_hash"] = _digest("other")
        self.assertEqual(assess_pilot_assurance(**args).blocking_code, "commit-unbound")

    def test_first_conflict_after_freshness_deadline_survives_restart(self):
        args = self.prepare()
        source = {key: args[key] for key in ("archive", "journal", "execution")}
        later = datetime.now(timezone.utc) + timedelta(minutes=8)
        observation = args["observation"]
        observation["current"].update(owner_hash=_digest("replacement"), observed_at=later.isoformat())
        observation["guest"]["observed_at"] = later.isoformat()
        with patch("ratelette.pilot_verification._verification_now", return_value=later), \
             patch("ratelette.pilot_assurance.datetime") as clock:
            clock.now.return_value = later
            with self.assertRaises(PilotDownstreamArchiveError):
                inspect_sealed_pilot_downstream(**source)
            result = assess_pilot_assurance(**args)
            self.assertEqual(result.blocking_code, "owner-revision-conflict")
            self.assertTrue(result.hold_retained)
            self.assert_manual(asdict(result))
            hold, = args["archive"].root.glob("assurance_hold_*")
            self.assertEqual(json.loads(hold.read_text())["record"]["downstream_archive_hash"],
                             observation["downstream_archive_hash"])
            self.assertEqual(assess_pilot_assurance(**source), result)
            with self.assertRaises(PilotDownstreamArchiveError):
                inspect_sealed_pilot_downstream(**source)

    def test_consistent_observation_still_requires_full_downstream_verification(self):
        args = self.prepare()
        later = datetime.now(timezone.utc) + timedelta(minutes=8)
        with patch("ratelette.pilot_verification._verification_now", return_value=later):
            result = assess_pilot_assurance(**args)
        self.assertEqual(result.blocking_code, "local-evidence-unresolved")
        self.assertFalse(result.hold_retained)
        self.assert_manual(asdict(result))

    def test_pair_change_during_comparison_never_binds_a_hold(self):
        from ratelette.pilot_assurance import _compare
        args = self.prepare()
        args["observation"]["current"]["revision_hash"] = _digest("new")
        root = args["archive"].root
        path, = root.glob("downstream_pair_*")

        def drift(*values):
            code = _compare(*values)
            envelope = json.loads(path.read_text())
            envelope["record"]["assessment"]["status"] = "blocked-manual-review"
            envelope["record_hash"] = _digest(envelope["record"])
            path.write_text(json.dumps(envelope))
            return code

        with patch("ratelette.pilot_assurance._compare", side_effect=drift):
            result = assess_pilot_assurance(**args)
        self.assertEqual(result.blocking_code, "local-evidence-unresolved")
        self.assertFalse(result.hold_retained)
        self.assertFalse(list(root.glob("assurance_hold_*")))
        self.assert_manual(asdict(result))

    def test_unexpected_fields_and_partial_hold_never_disclose_or_repair(self):
        args = self.prepare()
        packet = args["observation"]
        packet["guest"]["extra"] = "PRIVATE_QUOTE_DETAIL"
        result = assess_pilot_assurance(**args)
        self.assertEqual(result.blocking_code, "invalid-observation")
        hold, = args["archive"].root.glob("assurance_hold_*")
        self.assertNotIn("PRIVATE_QUOTE_DETAIL", hold.read_text())
        hold.write_text("{")
        result = assess_pilot_assurance(**args)
        self.assertEqual(result.blocking_code, "local-evidence-unresolved")
        self.assertEqual(hold.read_text(), "{")
        self.assert_manual(asdict(result))
