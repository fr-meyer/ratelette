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
from ratelette.pilot_assurance import DRIFT_SCHEMA, SCHEMA, assess_pilot_assurance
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

    def prepare(self, *, drift=False, edit_prior=None, edit_fresh=None):
        fixture = support.PilotAfterEvidenceTests(methodName="runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        day = datetime.now(timezone.utc).date() + timedelta(days=180)
        with patch("test_pilot_collection.DAY", day.isoformat()):
            return self.prepare_for_day(fixture, day, drift, edit_prior, edit_fresh)

    def prepare_for_day(self, fixture, day, drift, edit_prior, edit_fresh):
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
        if edit_prior:
            edit_prior(original["override_state"])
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
        if drift:
            with patch.dict(override):
                if edit_fresh:
                    edit_fresh(override)
                run.before = provider.collect("before")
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
        if drift:
            fresh = run.before.as_dict()["override_state"]
            identity = {
                "execution_id": run.handle.execution_id, "draft_hash": _digest(draft),
                "override_hash": _digest(fresh), "observed_at": fresh["observed_at"],
                "owner_hash": draft["owner_hash"], "revision_hash": draft["base_revision_hash"],
            }
            observation.update(schema_version=DRIFT_SCHEMA, fresh_identity=identity)
            args.update(preapproval_override=original["override_state"], fresh_identity_hash=_digest(identity))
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

    def test_distinct_observations_can_agree_without_changing_recovery(self):
        args = self.prepare(drift=True)
        archive, journal, execution = args["archive"], args["journal"], args["execution"]
        handle = archive.find_sealed_handle(journal=journal, execution=execution)
        packet = archive.inspect(journal=journal, handle=handle)
        fresh, prior = packet["normalized_snapshots"]["override_before"], args["preapproval_override"]
        self.assertNotEqual(prior["observed_at"], fresh["observed_at"])
        self.assertNotEqual(_digest(prior), _digest(fresh))
        self.assertEqual(prior["overrides"], fresh["overrides"])
        self.assertEqual(packet["recovery"]["status"], "investigation-required")
        self.assertEqual(packet["recovery"]["blocking_codes"], ["approved-rollback-scope-mismatch"])
        result = assess_pilot_assurance(**args)
        self.assertEqual(result.blocking_code, "independent-verification-required")
        self.assertFalse(result.hold_retained)
        self.assert_manual(asdict(result))
        self.assertEqual(archive.inspect(journal=journal, handle=handle), packet)
        # V1 cannot use V2 inputs or substitute the earlier hash for the archived one.
        args["observation"].update(schema_version=SCHEMA)
        args["observation"].pop("fresh_identity")
        self.assertEqual(assess_pilot_assurance(**args).blocking_code, "observation-unbound")
        args.pop("preapproval_override")
        args.pop("fresh_identity_hash")
        self.assertEqual(assess_pilot_assurance(**args).blocking_code, "draft-ownership-unproven")

    def test_predispatch_owner_or_revision_drift_is_retained_despite_matching_bounds(self):
        for key in ("owner_hash", "revision_hash"):
            with self.subTest(key=key):
                args = self.prepare(drift=True)
                identity = args["observation"]["fresh_identity"]
                identity[key] = _digest("replacement")
                args["fresh_identity_hash"] = _digest(identity)
                report = assess_pilot_assurance(**args)
                self.assertEqual(report.blocking_code, "predispatch-owner-revision-conflict")
                self.assertTrue(report.hold_retained)
                self.assert_manual(asdict(report))
                source = {k: args[k] for k in ("archive", "journal", "execution")}
                self.assertEqual(assess_pilot_assurance(**source), report)

    def test_each_bound_is_compared_against_the_original(self):
        for change in (dict(min_price=121), dict(max_price=301)):
            with self.subTest(change=change):
                args = self.prepare(drift=True, edit_fresh=lambda row: row.update(change))
                result = assess_pilot_assurance(**args)
                self.assertEqual(result.blocking_code, "predispatch-bounds-changed")
                self.assertTrue(result.hold_retained)
                self.assert_manual(asdict(result))

    def test_fresh_nested_timestamps_cannot_predate_collection(self):
        # The current collector forbids timestamps on raw rows. Exercise the
        # optional verifier fields on a private copy without editing the archive.
        from ratelette.pilot_assurance import _check_preapproval
        args = self.prepare(drift=True)
        archive, journal = args["archive"], args["journal"]
        handle = archive.find_sealed_handle(journal=journal, execution=args["execution"])
        packet = archive.inspect(journal=journal, handle=handle)
        prior, observation = args["preapproval_override"], args["observation"]
        fresh = packet["normalized_snapshots"]["override_before"]
        for row in (fresh["overrides"][0], fresh["listing_price_row"]):
            with patch.dict(row, observed_at=prior["observed_at"]):
                packet["snapshot_hashes"]["override_before"] = _digest(fresh)
                identity = dict(observation["fresh_identity"], override_hash=_digest(fresh))
                code = _check_preapproval(packet, prior, (120, 300), observation["draft"], identity, _digest(identity))
                self.assertEqual(code, "preapproval-override-invalid")

    def test_fresh_extra_controls_are_rejected(self):
        args = self.prepare(drift=True, edit_fresh=lambda row: row.update(update_children=False))
        result = assess_pilot_assurance(**args)
        self.assertEqual(result.blocking_code, "invalid-observation")
        self.assertTrue(result.hold_retained)
        self.assert_manual(asdict(result))

    def test_fresh_identity_needs_an_independent_digest_and_exact_observation(self):
        for key in ("execution_id", "draft_hash", "override_hash", "observed_at", "missing", "wrong"):
            with self.subTest(key=key):
                args = self.prepare(drift=True)
                identity = args["observation"]["fresh_identity"]
                if key == "missing":
                    args.pop("fresh_identity_hash")
                elif key == "wrong":
                    args["fresh_identity_hash"] = _digest("another observation")
                else:
                    original = args["preapproval_override"]
                    identity[key] = original["observed_at"] if key == "observed_at" else _digest(original)
                    args["fresh_identity_hash"] = _digest(identity)
                result = assess_pilot_assurance(**args)
                self.assertEqual(result.blocking_code, "fresh-identity-unbound")
                self.assertTrue(result.hold_retained)
                self.assert_manual(asdict(result))

    def test_preapproval_source_must_be_present_and_immutable(self):
        for key in ("missing", "observed_at", "evidence_ref"):
            with self.subTest(key=key):
                args = self.prepare(drift=True)
                if key == "missing":
                    args.pop("preapproval_override")
                    expected = "preapproval-override-invalid"
                else:
                    args["preapproval_override"][key] = args["observation"]["fresh_identity"]["observed_at"]
                    expected = "draft-ownership-unproven"
                result = assess_pilot_assurance(**args)
                self.assertEqual(result.blocking_code, expected)
                self.assertTrue(result.hold_retained)
                self.assert_manual(asdict(result))

    def test_invalid_original_is_refused_even_when_its_digest_is_approved(self):
        for change in (
            lambda p: p.update(observed_at=(datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()),
            lambda p: p.update(observed_at=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()),
            lambda p: p.update(source="another-source"),
            lambda p: p.update(property_id="foreign"),
            lambda p: p.update(currency="USD"),
            lambda p: p.update(overrides=[[]]),
            lambda p: p.update(overrides=[""]),
            lambda p: p.update(listing_price_row=[]),
            lambda p: p["overrides"][0].update(date="1999-01-01"),
            lambda p: p["overrides"][0].pop("min_price"),
            lambda p: p["overrides"][0].pop("max_price_type"),
            lambda p: p["overrides"][0].update(min_price_type="percent"),
            lambda p: p["overrides"][0].update(min_price=300, max_price=120),
            lambda p: p["overrides"][0].update(update_children=False),
            lambda p: p["overrides"][0].update(price=180),
            lambda p: p["listing_price_row"].update(price="179"),
        ):
            with self.subTest(line=change.__code__.co_firstlineno):
                result = assess_pilot_assurance(**self.prepare(drift=True, edit_prior=change))
                self.assertIn(result.blocking_code, {"invalid-observation", "preapproval-override-invalid"})
                self.assertTrue(result.hold_retained)
                self.assert_manual(asdict(result))

    def test_refusals_survive_two_fresh_processes_and_replacement_inputs(self):
        def conflict_with_extra_field(packet):
            packet["current"]["revision_hash"] = _digest("new")
            packet["note"] = "PRIVATE_NOTE"

        rows, expected, journals = [], [], {}
        for reason, change in (
            ("owner-revision-conflict", lambda p: p["current"].update(owner_hash=_digest("foreign"))),
            ("owner-revision-conflict", lambda p: p["current"].update(revision_hash=_digest("new"))),
            ("invalid-observation", conflict_with_extra_field),
            ("invalid-observation", lambda p: p["guest"].update(nightly_price=float("nan"))),
            ("invalid-observation", lambda p: p["current"].update(token="PRIVATE_NOTE")),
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
            for field in ("owner_hash", "revision_hash", "nightly_price", "guest_terms_hash", "request_hash",
                          "PRIVATE_NOTE"):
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

    def test_extra_fields_only_retain_a_hold_for_bound_observations(self):
        for drift in (False, True):
            with self.subTest(drift=drift):
                args = self.prepare(drift=drift)
                packet = args["observation"]
                packet["note"] = "PRIVATE_NOTE"
                for mismatch in (dict(schema_version="unknown"), dict(downstream_archive_hash=_digest("other"))):
                    with patch.dict(packet, mismatch):
                        result = assess_pilot_assurance(**args)
                        self.assertEqual(result.blocking_code, "observation-unbound")
                        self.assertFalse(result.hold_retained)
                self.assertFalse(list(args["archive"].root.glob("assurance_hold_*")))
                result = assess_pilot_assurance(**args)
                self.assertEqual(result.blocking_code, "invalid-observation")
                self.assertTrue(result.hold_retained)
                self.assert_manual(asdict(result))
                hold, = args["archive"].root.glob("assurance_hold_*")
                self.assertNotIn("PRIVATE_NOTE", hold.read_text())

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
