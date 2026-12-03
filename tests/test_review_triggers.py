import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from automation import review
from automation.review_smoke import automatic_metadata, dispatch_identity, main, subject_from_github
from automation.review_transport import verify_model_access
from test_review_attempt import Fixture


class WorkflowRunTests(unittest.TestCase):
    def test_model_check_accepts_only_the_pinned_model_and_never_requests_inference(self):
        def metadata(host, method, path, headers, body):
            self.assertEqual((host, method, path, body), ("api.anthropic.com", "GET", "/v1/models/test-model", None))
            self.assertEqual(headers["anthropic-workspace-id"], "wrkspc_Test")
            return {"type": "model", "id": "test-model"}
        verify_model_access("synthetic-key", "wrkspc_Test", "test-model", send=metadata)
        for key in ("", None, "  "):
            with self.assertRaisesRegex(ValueError, "credential"):
                verify_model_access(key, None, "test-model", send=lambda *args: self.fail("unexpected API call"))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            verify_model_access("synthetic-key", None, "test-model", send=lambda *args: {"type": "model", "id": "other"})

    def setUp(self):
        self.f = f = Fixture()
        f.repo["default_branch"] = "main"
        self.env = {
            "GITHUB_EVENT_NAME": "workflow_run", "GITHUB_REPOSITORY": review.REPOSITORY,
            "GITHUB_WORKFLOW_REF": f"{review.REPOSITORY}/.github/workflows/review-smoke.yml@refs/heads/main",
            "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": f.base,
        }
        association = {"number": 7, "base": {"sha": f.base}, "head": {"sha": f.head}}
        self.run = {
            "id": 100, "run_attempt": 1, "workflow_id": 9, "event": "pull_request",
            "status": "completed", "conclusion": "success", "repository": f.repo,
            "head_repository": f.repo, "path": review.WORKFLOW, "head_sha": f.head,
            "head_branch": "feature/review", "pull_requests": [association],
        }
        self.event = {"action": "completed", "repository": f.repo, "workflow_run": copy.deepcopy(self.run)}
        api = f.api
        api["actions/workflows/pr-validation.yml"] = {"id": 9, "path": review.WORKFLOW, "state": "active"}
        self.runs = {"total_count": 1, "workflow_runs": [copy.deepcopy(self.run)]}
        api[f"actions/workflows/pr-validation.yml/runs?event=pull_request&head_sha={f.head}&per_page=100"] = self.runs
        api["actions/runs/100"] = self.run
        api["actions/runs/100/attempts/1/jobs?per_page=100"] = {"total_count": 2, "jobs": [
            {"name": name, "status": "completed", "conclusion": "success", "head_sha": f.head}
            for name in ("policy-check", "automation-tests")
        ]}
        for sha in (f.base, f.head):
            api[f"contents/{review.WORKFLOW}?ref={sha}"] = {"sha": "c" * 40}
        api["git/ref/heads/main"] = {"object": {"sha": f.base}}
        self.policy = {
            "review-policy.json": {"mode": "metadata-only"},
            "gates.json": dict(project_state="running", active_gate="G01", completed_gates=["G00"],
                               eligible_issues=["MMO-G01-01"], suspended_gate=None, resume_target=None),
            "issues.json": {"issues": [{"github_issue_number": 1, "id": "MMO-G01-01", "gate": "G01"}]},
        }
        self.patch = patch("automation.review_smoke.read_policy", side_effect=self.policy.__getitem__)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def metadata(self):
        return automatic_metadata(self.event, self.f.base, self.f.api.__getitem__)

    def subject(self, number=7):
        f = self.f
        return subject_from_github(number, f.base, f.api.__getitem__, f.config, wakeup=self.event)

    def test_selects_subject_from_exact_validation_not_manual_input(self):
        self.assertIsNone(dispatch_identity(self.env))
        for bad in ({"PR_NUMBER": "7"}, {"GITHUB_EVENT_NAME": "issue_comment"}, {"GITHUB_REF": "refs/heads/feature"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dispatch_identity(dict(self.env, **bad))
        self.assertEqual(self.subject(), (self.f.pr, review.digest(self.f.config)))
        with self.assertRaisesRegex(ValueError, "no longer eligible"):
            self.subject(number=8)

    def test_skips_closed_and_draft_pr(self):
        for change in ({"state": "closed"}, {"state": "open", "draft": True}):
            with self.subTest(change=change):
                self.f.pr.update(change)
                report, pr = self.metadata()
                self.assertEqual(report["state"], "skipped")
                self.assertIsNone(pr)

    def test_fork_and_validation_from_another_workflow_stop(self):
        for change in ({"head_repository": {"full_name": "someone/fork"}}, {"workflow_id": 53}):
            with self.subTest(change=change):
                self.event["workflow_run"] = dict(self.run, **change)
                with self.assertRaises(ValueError):
                    self.subject()

    def test_completed_validation_with_skipped_checks_stops(self):
        self.f.api["actions/runs/100/attempts/1/jobs?per_page=100"]["jobs"][0]["conclusion"] = "skipped"
        with self.assertRaisesRegex(ValueError, "policy-check"):
            self.subject()

    def test_new_validation_or_rerun_supersedes_stale_event(self):
        self.runs["workflow_runs"].append(dict(self.run, id=101, conclusion="failure"))
        self.runs["total_count"] = 2
        with self.assertRaisesRegex(ValueError, "newer validation superseded"):
            self.subject()
        self.run["run_attempt"] = 2
        with self.assertRaisesRegex(ValueError, "validation run was superseded"):
            self.subject()

    def test_stale_base_or_head_stops_automatic_subject(self):
        f = self.f
        f.api["git/ref/heads/main"]["object"]["sha"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "default branch changed"):
            self.subject()
        f.api["git/ref/heads/main"]["object"]["sha"] = f.base
        f.pr["head"]["sha"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "PR revision changed"):
            self.subject()

    def test_changed_validation_blob_stops_automatic_subject(self):
        self.f.api[f"contents/{review.WORKFLOW}?ref={self.f.head}"]["sha"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "unmodified validation workflow"):
            self.subject()

    def test_renamed_review_code_needs_owner_review(self):
        [file] = self.f.api["pulls/7/files?per_page=100&page=1"]
        file.update(status="renamed", previous_filename="automation/review.py")
        report, _ = self.metadata()
        self.assertEqual(report["reason"], "protected_review_changes")
        with self.assertRaisesRegex(ValueError, "no longer eligible"):
            self.subject()

    def test_automatic_metadata_modes_pass_no_secret_or_trigger_pr(self):
        for mode in ("metadata-only", "owner-pilot"):
            with self.subTest(mode=mode):
                self.policy["review-policy.json"] = {"mode": mode}
                self.assert_automatic_metadata_only()

    def assert_automatic_metadata_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            event = path / "event.json"
            event.write_text(json.dumps(self.event), encoding="utf-8")
            env = dict(self.env, GITHUB_EVENT_PATH=str(event), GITHUB_OUTPUT=str(path / "output"),
                       GITHUB_STEP_SUMMARY=str(path / "summary"), METADATA_TOKEN="read-only")

            def transport(method, endpoint, body):
                self.assertEqual((method, body), ("GET", None))
                return self.f.api[endpoint.removeprefix(f"repos/{review.REPOSITORY}/")]

            with (patch("automation.review_smoke.os") as process_os,
                  patch("automation.review_smoke.github_transport", return_value=transport) as github,
                  patch("builtins.print")):
                process_os.environ = env
                main(["enabled"])
            github.assert_called_once_with("read-only", role="reader", repository=review.REPOSITORY)
            self.assertEqual((path / "output").read_text(encoding="utf-8"), "enabled=false\npr=7\n")
            self.assertIn("Validation and review metadata verified.", (path / "summary").read_text(encoding="utf-8"))

    def test_owner_pilot_manual_enable_verifies_identity_without_secrets(self):
        self.policy["review-policy.json"] = dict(self.f.config, mode="owner-pilot")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            env = dict(self.env, GITHUB_EVENT_NAME="workflow_dispatch", PR_NUMBER="7",
                       GITHUB_ACTOR=review.OWNER, GITHUB_TRIGGERING_ACTOR=review.OWNER, GITHUB_OUTPUT=str(output))
            with (patch("automation.review_smoke.os") as process_os,
                  patch("automation.review_smoke.github_transport") as github,
                  patch("builtins.print")):
                process_os.environ = dict(env, GITHUB_TRIGGERING_ACTOR="someone")
                with self.assertRaisesRegex(ValueError, "owner dispatch"):
                    main(["enabled"])
                process_os.environ = env
                main(["enabled"])
            github.assert_not_called()
            self.assertEqual(output.read_text(encoding="utf-8"), "enabled=true\npr=7\n")

    def test_denied_automatic_authorization_exposes_only_ledger_credential(self):
        self.policy["review-policy.json"] = self.f.config
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            env = dict(self.env, GITHUB_RUN_ID="10", GITHUB_RUN_ATTEMPT="1", VALIDATED_PR_NUMBER="7",
                       GITHUB_OUTPUT=str(path / "output"), GITHUB_STEP_SUMMARY=str(path / "summary"),
                       RUNNER_TEMP=directory, LEDGER_TOKEN="ledger-only")
            with (patch("automation.review_smoke.os") as process_os,
                  patch("automation.review_smoke.github_transport") as github,
                  patch("automation.review_smoke.execute", return_value=False) as execute,
                  patch("builtins.print")):
                process_os.environ = env
                main(["authorize"])
            github.assert_called_once_with("ledger-only", role="ledger", repository=self.f.host)
            self.assertTrue(execute.call_args.kwargs["automatic"])
            self.assertEqual((path / "output").read_text(encoding="utf-8"), "proceed=false\n")
            self.assertIn("Automatic review skipped.", (path / "summary").read_text(encoding="utf-8"))
