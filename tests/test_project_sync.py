import unittest
from unittest.mock import Mock, patch

from automation import project_sync as sync


class ProjectSyncTests(unittest.TestCase):
    repo = "Maeximilion/caravan-prototype"

    def setUp(self):
        self.row = {"gate": "G01", "id": "MMO-G01-01", "github_node_id": "issue1",
                    "github_issue_number": 8, "plan_kind": "Work package"}
        self.policy = {"active_gate": "G01", "project_state": "running",
                       "eligible_issues": ["MMO-G01-01"], "completed_gates": [],
                       "suspended_gate": None, "resume_target": None, "bootstrap_exception": {"scope": "setup"}}
        self.issue = {"number": 8, "state": "OPEN", "labels": set(), "prs": []}
        self.evidence = {}

    def status(self):
        return sync.desired(self.row, self.issue, self.policy, self.evidence)["Status"]

    def test_owner_scope_and_actual_acceptance(self):
        self.assertEqual(self.status(), "Todo")
        self.issue["state"] = "CLOSED"
        self.assertEqual(self.status(), "Blocked")
        self.evidence["accepted"] = {"date": "2026-12-01", "reference": "acceptance/01.md"}
        self.assertEqual(self.status(), "Done")
        self.row["gate"] = "G02"
        self.assertEqual(self.status(), "Blocked")

    def test_review_checks_linked_repository_head_and_draft(self):
        pr = {"number": 44, "id": "pr4", "repository": {"nameWithOwner": self.repo}, "baseRefName": "main",
              "state": "OPEN", "isDraft": False, "headRefOid": "abcd", "changedFiles": 1, "body": "Closes #8"}
        fresh = {"node": {"headRefOid": "abcd", "state": "OPEN", "body": "Closes #8"}}
        with patch.object(sync.subprocess, "run", return_value=Mock(stdout=b'{"path":"README.md"}')) as run, \
                patch.object(sync, "graphql", return_value=fresh):
            def matches(candidate):
                return sync.pr_in_scope(candidate, self.issue, self.policy, [self.row], self.repo)
            self.issue["in_review"] = matches(pr)
            self.assertEqual(self.status(), "In review")
            self.issue.update(in_review=False, draft_in_scope=matches({**pr, "isDraft": True}))
            self.assertEqual(self.status(), "In progress")
            for key, value in (("state", "CLOSED"), ("headRefOid", "other"),
                               ("body", "Closes #9"), ("repository", {"nameWithOwner": "other/repo"})):
                with self.subTest(key=key):
                    self.assertFalse(matches({**pr, key: value}))
            run.return_value.stdout = b'{"path":"README.md","previous":"Game/World.uasset"}'
            self.assertFalse(matches(pr))

    def test_paused_or_ineligible_cannot_start(self):
        self.evidence["started"] = {"date": "2026-12-01", "reference": "scope/01.md"}
        self.assertEqual(self.status(), "In progress")
        self.policy["eligible_issues"] = []
        self.assertEqual(self.status(), "Blocked")
        self.policy.update(project_state="paused", active_gate=None)
        self.assertIn("gate: inactive", sync.active_filter(self.policy))
        self.assertEqual(self.status(), "Blocked")

    def test_gate_transition_releases_an_imported_locked_issue(self):
        manual = {"priority: high", "area: gameplay"}
        self.row.update(gate="G02", id="MMO-G02-01")
        self.issue["labels"] = manual | {"status: blocked"}
        self.assertEqual(self.status(), "Blocked")
        change = sync.label_changes(self.row, self.policy, self.status(), self.issue["labels"])
        self.assertEqual(change, ({"status: locked"}, {"status: blocked"}))
        self.issue["labels"] = manual | {"status: locked"}
        self.policy.update(active_gate="G02", completed_gates=["G00", "G01"],
                           eligible_issues=["MMO-G02-01"], bootstrap_exception=None)
        self.assertEqual(self.status(), "Todo")
        self.assertEqual(sync.label_changes(self.row, self.policy, self.status(), self.issue["labels"]),
                         (set(), {"status: locked"}))
        self.assertEqual(sync.label_changes(self.row, self.policy, self.status(), manual), (set(), set()))

    def test_pending_bootstrap_product_and_evidenced_blocker(self):
        pending = {**self.row, "gate": "G00", "id": "MMO-G00-07"}
        self.assertEqual(sync.label_changes(pending, self.policy, "Blocked", set()),
                         ({"status: blocked"}, set()))
        self.evidence["blocked"] = {"reference": "decision/hold", "date": "2026-12-01"}
        self.assertEqual(self.status(), "Blocked")
        self.issue["state"] = "CLOSED"
        self.evidence["accepted"] = {"reference": "decision/acceptance", "date": "2026-12-02"}
        self.assertEqual(self.status(), "Done")
        self.assertEqual(sync.label_changes(self.row, self.policy, self.status(), {"status: blocked"}),
                         (set(), {"status: blocked"}))

    def test_label_mutations_keep_manual_labels_and_use_repository_token(self):
        labels = {"repository": {"blocked": {"id": "B", "name": "status: blocked"},
                                 "locked": {"id": "L", "name": "status: locked"}}}
        with patch.object(sync, "graphql", return_value=labels):
            ops = sync.issue_label_operations([("issue", {"status: blocked"}, {"status: locked"})], self.repo)
        self.assertEqual([(op[0], op[1]["labelIds"]) for op in ops],
                         [("addLabelsToLabelable", ["B"]), ("removeLabelsFromLabelable", ["L"])])
        test_environment = {"GITHUB_ACTIONS": "true", "GH_TOKEN": "project-fixture",
                            "ISSUE_LABEL_TOKEN": "repo-fixture"}
        with patch.object(sync, "os", Mock(environ=test_environment)), \
                patch.object(sync.subprocess, "run", return_value=Mock(stdout=b'{"data":{}}')) as run:
            list(sync.write_batch(ops, issue_write=True))
            self.assertEqual(run.call_args.kwargs["env"]["GH_TOKEN"], "repo-fixture")
            sync.graphql("query{viewer{login}}")
            self.assertEqual(run.call_args.kwargs["env"]["GH_TOKEN"], "project-fixture")

    def test_repeat_and_drift_use_current_values(self):
        wanted = sync.desired(self.row, self.issue, self.policy, {})
        item = {"isArchived": False, "status": {"name": "Todo"}, "kind": {"name": "Work package"},
                "start": None, "target": None}
        self.assertEqual(sync.changes(item, wanted), {})
        item.update(status={"name": "Done"}, target={"date": "2027-01-01"})
        self.assertEqual(sync.changes(item, wanted), {"Status": "Todo", "Target date": None})

    def test_read_only_default_and_no_write_on_zero_changes(self):
        config = {"id": "board"}
        with patch.object(sync, "plan", return_value=({}, ["issue"], [], [], [])), \
                patch.object(sync, "graphql", side_effect=AssertionError):
            self.assertEqual(sync.reconcile(config, {}, [self.row])["added"], 1)
        with patch.object(sync, "plan", return_value=({}, [], [], [], [])), \
                patch.object(sync, "graphql", side_effect=AssertionError):
            self.assertEqual(sync.reconcile(config, {}, [self.row], apply=True)["field_updates"], 0)

    def test_missing_data_does_not_authorize_mutations(self):
        with self.assertRaises(ValueError):
            sync.complete({"pageInfo": {"hasNextPage": True}, "nodes": []})
        with self.assertRaises(ValueError):
            sync.evidence_date({"target": {"reference": "", "date": "2027-01-01"}}, "target")
