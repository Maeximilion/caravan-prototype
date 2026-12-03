import copy
import unittest

from automation import review
from automation.review_budget import maximum_cost, reserve, settle
from automation.review_result import checked_result, fingerprint


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.repo = {"full_name": review.REPOSITORY, "default_branch": "main"}
        self.base, self.head = "a" * 40, "b" * 40
        pr_ref = {"number": 7, "head": {"sha": self.head}, "base": {"sha": self.base}}
        self.run = {"id": 101, "run_attempt": 1,
                    "event": "pull_request", "status": "completed", "conclusion": "success",
                    "workflow_id": 41, "path": review.WORKFLOW, "repository": self.repo,
                    "head_repository": self.repo, "head_sha": self.head,
                    "head_branch": "feature/review",
                    "pull_requests": [pr_ref]}
        self.event = {"action": "completed", "repository": self.repo, "workflow_run": self.run}
        self.pr = {"number": 7, "state": "open", "draft": False, "body": "Closes #1",
                   "user": {"login": review.OWNER, "type": "User"}, "changed_files": 1,
                   "head": {"sha": self.head, "repo": self.repo, "ref": "feature/review"},
                   "base": {"sha": self.base, "repo": self.repo, "ref": "main"}}
        self.responses = {
            "actions/runs/101": copy.deepcopy(self.run),
            "actions/workflows/pr-validation.yml": {"id": 41, "path": review.WORKFLOW,
                                                   "state": "active"},
            "pulls/7": self.pr, "git/ref/heads/main": {"object": {"sha": self.base}},
            "actions/runs/101/attempts/1/jobs?per_page=100": {
                "total_count": 2,
                "jobs": [
                    {"name": name, "status": "completed", "conclusion": "success", "head_sha": self.head}
                    for name in ("policy-check", "automation-tests")
                ],
            },
            "pulls/7/files?per_page=100&page=1": [
                {"status": "renamed", "previous_filename": "old.txt", "filename": "new.txt"}],
        }
        self.calls = []

    def prepare(self):
        return review.prepare_run(self.event, self.base, self.responses.__getitem__,
                                  lambda pr, paths: self.calls.append(paths))

    def test_reads_only_metadata_and_keeps_review_outstanding(self):
        self.event["workflow_run"]["artifacts_url"] = "unused"
        result = self.prepare()
        self.assertEqual(self.calls, [["new.txt", "old.txt"]])
        self.assertEqual((result["base"], result["head"]), (self.base, self.head))
        self.assertEqual((result["inference_calls"], result["state"]), (0, "action_required"))

    def test_fails_closed_on_wrong_trigger_or_workflow(self):
        for field, value in (("event", "issue_comment"), ("conclusion", "skipped"),
                             ("workflow_id", 9), ("path", ".github/workflows/other.yml"),
                             ("head_sha", "c" * 40), ("pull_requests", [])):
            with self.subTest(field=field):
                run = dict(self.run, **{field: value})
                with self.assertRaises(ValueError):
                    review.run_subject(dict(self.event, workflow_run=run),
                                       self.responses["actions/workflows/pr-validation.yml"])

    def test_stale_or_ineligible_pr_rejected(self):
        for part in ({"state": "closed"}, {"draft": True},
                     {"head": dict(self.pr["head"], sha="c" * 40)},
                     {"user": {"login": "someone", "type": "User"}},
                     {"base": dict(self.pr["base"], ref="feature")}):
            with self.subTest(part=part), self.assertRaises(ValueError):
                review.validate_pr(dict(self.pr, **part), 7, self.base, self.head)
        next_head = dict(self.pr, head=dict(self.pr["head"], sha="c" * 40))
        self.responses["pulls/7"] = next_head
        with self.assertRaisesRegex(ValueError, "PR revision changed"):
            self.prepare()
        self.assertFalse(self.calls)
        self.responses["pulls/7"] = self.pr
        self.responses["git/ref/heads/main"]["object"]["sha"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "default branch changed"):
            self.prepare()

    def test_successful_workflow_needs_both_exact_successful_jobs_on_the_reviewed_head(self):
        path = "actions/runs/101/attempts/1/jobs?per_page=100"
        policy_job, tests_job = self.responses[path]["jobs"]
        for reason, jobs in (
            ("automation-tests", [policy_job]),
            ("automation-tests", [policy_job, dict(tests_job, name="Automation-tests")]),
            ("automation-tests", [policy_job, tests_job, tests_job]),
            ("automation-tests", [policy_job, dict(tests_job, conclusion="skipped")]),
            ("automation-tests", [policy_job, dict(tests_job, head_sha="c" * 40)]),
            ("policy-check", [dict(policy_job, conclusion="failure"), tests_job]),
        ):
            with self.subTest(reason=reason, jobs=jobs):
                self.responses[path] = {"total_count": len(jobs), "jobs": jobs}
                with self.assertRaisesRegex(ValueError, reason):
                    self.prepare()
                self.assertFalse(self.calls)
        self.responses[path] = {"total_count": 2, "jobs": [policy_job]}
        with self.assertRaisesRegex(ValueError, "inventory incomplete"):
            self.prepare()

    def test_api_readback_rejects_replaced_run(self):
        self.responses["actions/runs/101"]["run_attempt"] += 1
        with self.assertRaisesRegex(ValueError, "superseded"):
            self.prepare()

    def test_closed_and_draft_pr_skip_only_after_identity_verification(self):
        del self.responses["actions/runs/101/attempts/1/jobs?per_page=100"]
        for change in ({"state": "closed", "merged": False}, {"draft": True}):
            with self.subTest(change=change):
                self.responses["pulls/7"] = dict(self.pr, **change)
                self.assertEqual(self.prepare()["state"], "skipped")
                self.assertFalse(self.calls)
                self.responses["pulls/7"]["user"] = {"login": "other", "type": "User"}
                with self.assertRaises(ValueError):
                    self.prepare()

    def closed_validation(self):
        self.run["pull_requests"] = []
        self.responses["actions/runs/101"]["pull_requests"] = []
        self.pr["state"] = "closed"
        endpoint = f"commits/{self.head}/pulls?per_page=100"
        self.responses[endpoint] = [copy.deepcopy(self.pr)]
        del self.responses["pulls/7/files?per_page=100&page=1"]
        return endpoint

    def test_delayed_closed_validation_skips_even_after_main_advanced(self):
        original_association = self.run["pull_requests"]
        self.closed_validation()
        for association in ([], original_association):
            with self.subTest(wake_associated=bool(association)):
                self.run["pull_requests"] = association
                result = review.prepare_run(self.event, "d" * 40, self.responses.__getitem__,
                                            lambda *_: self.fail("closed PR reached the gate"))
                self.assertEqual(result, {"pull_request": 7, "head": self.head, "state": "skipped",
                                          "reason": "validated_pr_already_closed", "inference_calls": 0})

    def test_recovered_association_cannot_admit_an_open_or_unconfirmed_pr(self):
        endpoint = self.closed_validation()
        closed = self.responses[endpoint][0]
        for rows, reason in (([], "no PR"), ([closed, dict(closed, number=8)], "multiple PRs"),
                             (None, "invalid response"), ([dict(closed, state="open")], "still open")):
            with self.subTest(reason=reason):
                self.responses[endpoint] = rows
                with self.assertRaisesRegex(ValueError, reason):
                    self.prepare()
        self.responses[endpoint] = [closed]
        self.pr["state"] = "open"
        with self.assertRaisesRegex(ValueError, "still open"):
            self.prepare()
        self.assertFalse(self.calls)

    def test_unavailable_commit_association_hides_api_details(self):
        endpoint = self.closed_validation()

        def fetch(path):
            if path == endpoint:
                raise ValueError("untrusted response text")
            return self.responses[path]

        with self.assertRaisesRegex(review.AssociationError,
                                    r"\AGitHub commit-to-PR association is unavailable\.\Z"):
            review.prepare_run(self.event, self.base, fetch,
                               lambda *_: self.fail("unavailable lookup reached the gate"))

    def test_ambiguous_run_associations_do_not_use_commit_lookup(self):
        original_association = self.run["pull_requests"]
        self.closed_validation()
        for source in (self.run, self.responses["actions/runs/101"]):
            with self.subTest(wakeup=source is self.run):
                source["pull_requests"] = [original_association[0], dict(original_association[0], number=8)]
                with self.assertRaisesRegex(ValueError, "ambiguous PR associations"):
                    self.prepare()
                source["pull_requests"] = []

    def test_recovered_association_rejects_changes_to_pr_identity(self):
        self.closed_validation()
        original = self.pr
        for changes in ({"number": 8}, {"head": dict(original["head"], sha="c" * 40)},
                        {"head": dict(original["head"], ref="feature/other")},
                        {"head": dict(original["head"], repo={"full_name": "other/repo"})},
                        {"base": dict(original["base"], ref="other")},
                        {"base": dict(original["base"], sha="c" * 40)},
                        {"user": {"login": "other", "type": "User"}}):
            with self.subTest(changes=changes):
                self.responses["pulls/7"] = dict(original, **changes)
                with self.assertRaises(ValueError):
                    self.prepare()
        self.assertFalse(self.calls)

    def test_recovered_association_still_requires_exact_successful_validation(self):
        self.closed_validation()
        self.responses["actions/runs/101/attempts/1/jobs?per_page=100"]["jobs"][1]["head_sha"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "automation-tests"):
            self.prepare()
        self.assertFalse(self.calls)

    def test_lost_association_needs_matching_run_and_wakeup_evidence(self):
        original_association = self.run["pull_requests"]
        self.closed_validation()
        live = self.responses["actions/runs/101"]
        for changes in ({"head_sha": "c" * 40}, {"head_branch": "other"}, {"run_attempt": 2},
                        {"head_repository": {"full_name": "other/repo"}},
                        {"pull_requests": None}, {"pull_requests": original_association}):
            with self.subTest(changes=changes):
                self.responses["actions/runs/101"] = dict(live, **changes)
                with self.assertRaises(ValueError):
                    self.prepare()
        self.responses["actions/runs/101"] = live
        self.run["pull_requests"] = [dict(original_association[0], number=8)]
        with self.assertRaisesRegex(ValueError, "wakeup PR"):
            self.prepare()
        self.assertFalse(self.calls)

    def test_path_pagination_and_caps(self):
        first = [{"filename": str(i), "status": "added"} for i in range(100)]
        pages = [first, [{"filename": "100", "status": "added"}]]
        self.assertEqual(len(review.changed_paths(7, 101, lambda _: pages.pop(0))), 101)
        with self.assertRaises(ValueError):
            review.changed_paths(7, 101, lambda _: [])
        with self.assertRaises(ValueError):
            review.changed_paths(7, 3001, lambda _: self.fail("unexpected fetch"))
        with self.assertRaises(ValueError):
            review.changed_paths(7, 2, lambda _: [first[0], first[0]])

    def test_rejects_policy_escalation_or_denied_gate(self):
        policy = review.read_policy("review-policy.json")
        self.assertIn("configured", review.inspect_policy(dict(policy, mode="approved-inference")))
        self.assertIn("paused", review.inspect_policy(dict(policy, mode="metadata-only")))
        self.assertLessEqual(maximum_cost(policy["input_token_bound"], policy["output_token_limit"],
                                          policy["input_price_per_million_microusd"],
                                          policy["output_price_per_million_microusd"]), 2_250_000)
        with self.assertRaises(ValueError):
            review.inspect_policy(dict(policy, mode="live"))
        def denied(pr, paths):
            raise ValueError("gate denied")
        with self.assertRaisesRegex(ValueError, "gate denied"):
            review.prepare_run(self.event, self.base, self.responses.__getitem__, denied)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.pr1, self.pr2 = "a" * 64, "b" * 64

    def reserve(self, entries, key, amount, month="2026-12", expected=None):
        return reserve(entries, key, expected_digest=review.digest(entries) if expected is None else expected,
                       month=month, maximum=amount, price_version="fixture", cap_usd=50)

    def test_price_rounds_up_and_refuses_unknown_bounds(self):
        self.assertEqual(maximum_cost(101, 2, 2_000_000, 10_000_000), 222)
        self.assertEqual(maximum_cost(1, 1, 1, 1), 1)
        for value in (None, -1, 0, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                maximum_cost(value, 1, 1, 1)

    def test_exact_limit_duplicate_conflict_and_timeout(self):
        empty = {}
        booked = self.reserve(empty, self.pr1, 50_000_000)
        self.assertIs(booked, self.reserve(booked, self.pr1, 50_000_000))
        with self.assertRaisesRegex(ValueError, "ledger revision"):
            self.reserve(booked, self.pr2, 1, expected=review.digest(empty))
        with self.assertRaisesRegex(ValueError, "exhausted"):
            self.reserve(booked, self.pr2, 1)
        with self.assertRaisesRegex(ValueError, "unsettled"):
            self.reserve(booked, self.pr2, 1, month="2027-01")
        self.assertIsNone(booked[self.pr1]["actual"])

    def test_settlement_and_rollover(self):
        held = self.reserve({}, self.pr1, 50_000_000)
        def bill(entries, amount, month="2026-12"):
            return settle(entries, self.pr1, expected_digest=review.digest(entries),
                          provider_month=month, actual=amount)
        with self.assertRaises(ValueError):
            bill(held, 100, month="2027-01")
        with self.assertRaises(ValueError):
            bill(held, 50_000_001)
        settled = bill(held, 40_000_000)
        self.assertIs(settled, bill(settled, 40_000_000))
        with self.assertRaises(ValueError):
            bill(settled, 39_999_999)
        self.reserve(settled, self.pr2, 10_000_000)
        self.reserve(settled, self.pr2, 50_000_000, "2027-01")


class ResultTests(unittest.TestCase):
    def setUp(self):
        self.anchors = {"readme.md": {"RIGHT": [4], "LEFT": [2]}}
        self.payload = dict(schema_version=1, complete=True, summary="Mock.",
                            coverage=["readme.md"], findings=[], limitations=[])
        self.finding = dict(severity="P1", title="Example", path="readme.md", side="RIGHT",
                            line=4, scenario="Fixture", impact="Fixture", expected_behavior="Fixture")

    def test_valid_fixture_never_means_real_review(self):
        self.assertEqual(checked_result(self.payload, self.anchors), "mock_clean")
        self.payload["findings"] = [self.finding] * 5
        self.assertEqual(checked_result(self.payload, self.anchors), "findings_require_triage")

    def test_incomplete_coverage_or_invalid_location(self):
        for changed in ({"complete": False}, {"limitations": ["missing context"]},
                        {"coverage": []}, {"coverage": ["readme.md"] * 2},
                        {"findings": [dict(self.finding, line=5)]},
                        {"findings": [dict(self.finding, side="LEFT")]},
                        {"findings": [dict(self.finding, severity="P2")] * 4}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                checked_result(dict(self.payload, **changed), self.anchors)

    def test_fingerprint_binds_complete_context(self):
        parts = dict(repository=review.REPOSITORY, number=3, base="a" * 40, head="b" * 40,
                     policy="a" * 64, prompt="b" * 64, manifest="c" * 64, model="fixture")
        original = fingerprint(**parts)
        self.assertEqual(original, fingerprint(**copy.deepcopy(parts)))
        for key in ("base", "head", "policy", "prompt", "manifest", "model"):
            self.assertNotEqual(original, fingerprint(**dict(parts, **{key: "d" * len(parts[key])})))
