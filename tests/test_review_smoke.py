from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation import review
from automation.review_adapters import PrivateLedger
from automation.review_attempt import snapshot
from automation.review_smoke import StageFiles, dispatch_identity, execute, subject_from_github
from automation.review_transport import IDENTITY_QUERY
from test_review_attempt import Fixture


class OwnerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.f = f = Fixture()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.files = StageFiles(Path(self.temp.name))
        self.clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        for key in ("bounded_account_evidence", "isolation_evidence", "absolute_input_bound_evidence"):
            f.config[key] = review.digest(key)
        self.ledger = PrivateLedger(f.ledger_api, host=f.host, pool="one")
        self.record = {
            "owner": review.OWNER, "repository": review.REPOSITORY, "pool": "one",
            "config_digest": review.digest(f.config), "pr": 7, "head": f.head, "base": f.base,
            "publisher_id": "independent", "consumer_perimeter_verified": True,
            "provider_maximum_verified": True, "auto_topup_disabled": True, "main_environment_verified": True,
            "publisher_independence_verified": True, "utc_period_verified": True, "maximum_monthly_usd": 50,
            "valid_from": "2026-12-01T00:00:00+00:00", "valid_until": "2026-12-02T00:00:00+00:00",
            **{k: f.config[k] for k in ("bounded_account_evidence", "isolation_evidence",
                                        "absolute_input_bound_evidence")},
        }
        self.ledger.approval = lambda: self.record
        self.viewer = {"id": "independent", "login": "fixture-publisher"}

    def run_stages(self, *stages):
        f = self.f
        def publisher(method, path, body):
            if method == "POST" and path == "graphql" and body == IDENTITY_QUERY:
                return {"data": {"viewer": self.viewer}}
            return f.publisher(method, path, body)
        def current():
            return snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        for stage in stages:
            services = {
                "prepare": {"current": current}, "identity": {"publisher": publisher},
                "reserve": {"ledger": self.ledger}, "refresh": {"current": current},
                "infer": {"provider": f.model, "read": f.api.__getitem__},
                "settle": {"ledger": self.ledger}, "publish": {"current": current, "publisher": publisher}
            }[stage]
            execute(stage, files=self.files, config=f.config, clock=self.clock, **services)

    def test_isolated_stages_and_duplicate_dispatch(self):
        self.f.api["git/ref/heads/main"] = {"object": {"sha": self.f.base}}
        stages = ["prepare", "identity", "reserve", "refresh", "infer", "settle", "publish"]
        self.run_stages(*stages)
        self.assertEqual(self.f.model_calls, 1)
        self.assertEqual(len(self.f.posts), 2)
        with tempfile.TemporaryDirectory() as second:
            self.files = StageFiles(Path(second))
            self.run_stages(*stages)
        self.assertEqual(self.f.model_calls, 1)
        self.assertEqual(len(self.f.posts), 2)

    def test_self_publisher_or_missing_identity_never_reserves_or_infers(self):
        f = self.f
        f.config["publisher_id"] = f.pr["user"]["node_id"]
        with self.assertRaisesRegex(ValueError, "independent publisher"):
            self.run_stages("prepare")
        f.config["publisher_id"] = "independent"
        self.viewer["id"] = f.pr["user"]["node_id"]
        with self.assertRaisesRegex(ValueError, "not authenticated"):
            self.run_stages("prepare", "identity")
        self.assertEqual((f.entries, f.model_calls, f.posts), ({}, 0, []))

    def test_invalid_private_approval_blocks_before_reservation(self):
        for field in ("consumer_perimeter_verified", "provider_maximum_verified", "main_environment_verified",
                      "config_digest", "absolute_input_bound_evidence", "head", "valid_until"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                self.files = StageFiles(Path(directory))
                self.ledger.approval = lambda: dict(self.record, **{field: False if "verified" in field else
                                                                   "2020-01-01T00:00:00+00:00"})
                with self.assertRaises(ValueError):
                    self.run_stages("prepare", "identity", "reserve")
        self.assertEqual((self.f.entries, self.f.model_calls, self.f.posts), ({}, 0, []))

    def test_freshness_or_timeout_never_rebuys(self):
        self.f.api["git/ref/heads/main"] = {"object": {"sha": self.f.base}}
        self.run_stages("prepare", "identity", "reserve", "refresh")
        self.f.timeout = True
        with self.assertRaises(TimeoutError):
            self.run_stages("infer")
        with self.assertRaises(FileExistsError):
            self.run_stages("infer")
        self.assertIsNone(next(iter(self.f.entries.values()))["actual"])
        self.assertEqual((self.f.model_calls, self.f.posts), (1, []))

    def test_wrong_dispatch_ref_owner_or_input_rejected(self):
        env = dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REPOSITORY=review.REPOSITORY,
                   GITHUB_WORKFLOW_REF=review.REPOSITORY + "/.github/workflows/review-smoke.yml@refs/heads/main",
                   GITHUB_REF="refs/heads/main", GITHUB_ACTOR=review.OWNER, GITHUB_TRIGGERING_ACTOR=review.OWNER,
                   GITHUB_SHA=self.f.base, PR_NUMBER="7")
        self.assertEqual(dispatch_identity(env), 7)
        for key in ("GITHUB_EVENT_NAME", "GITHUB_WORKFLOW_REF", "GITHUB_REF", "GITHUB_ACTOR",
                    "GITHUB_TRIGGERING_ACTOR", "GITHUB_SHA", "PR_NUMBER"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                dispatch_identity(dict(env, **{key: "other"}))

    def test_manual_subject_uses_real_precheck_shape(self):
        f = self.f
        f.api["git/ref/heads/main"] = {"object": {"sha": f.base}}
        f.api["actions/workflows/pr-validation.yml"] = {"id": 9, "path": review.WORKFLOW, "state": "active"}
        run = {"id": 100, "run_attempt": 1, "workflow_id": 9, "event": "pull_request",
               "status": "completed", "conclusion": "success", "repository": f.repo, "head_repository": f.repo,
               "path": review.WORKFLOW, "head_sha": f.head, "pull_requests": [
                   {"number": 7, "base": {"sha": f.base}, "head": {"sha": f.head}}]}
        f.api[f"actions/workflows/pr-validation.yml/runs?event=pull_request&head_sha={f.head}&per_page=100"] = {
            "total_count": 1, "workflow_runs": [run]}
        f.api["actions/runs/100"] = run
        jobs = [{"name": n, "status": "completed", "conclusion": "success", "head_sha": f.head}
                for n in ("automation-tests", "policy-check")]
        f.api["actions/runs/100/attempts/1/jobs?per_page=100"] = {"total_count": 2, "jobs": jobs}
        for sha in (f.base, f.head):
            f.api[f"contents/{review.WORKFLOW}?ref={sha}"] = {"sha": "c" * 40}
        policy = dict(project_state="running", active_gate="G01", completed_gates=["G00"],
                      eligible_issues=["MMO-G01-01"], suspended_gate=None, resume_target=None)
        registry = {"issues": [{"github_issue_number": 1, "id": "MMO-G01-01", "gate": "G01"}]}
        with patch("automation.review_smoke.read_policy", side_effect=[policy, registry]):
            self.assertEqual(subject_from_github(7, f.base, f.api.__getitem__, f.config)[0], f.pr)
        jobs[0]["conclusion"] = "skipped"
        with self.assertRaisesRegex(ValueError, "skipped"):
            subject_from_github(7, f.base, f.api.__getitem__, f.config)
