import base64
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from functools import partial
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from automation import review
from automation.review_adapters import PrivateLedger, finding_body, verify_publication
from automation.review_attempt import publication_evidence, snapshot
from automation.review_smoke import (
    StageFiles, cli, dispatch_identity, execute, review_activity, subject_from_github, wait_for_review_activity,
)
from automation.review_transport import IDENTITY_QUERY, github_transport, json_request, messages_transport
from test_review_attempt import Fixture


REVIEW_STAGES = ("prepare", "identity", "reserve", "refresh", "infer", "settle", "publish")
SUMMARY_MARKER = "<!-- caravan-review:summary -->\n"


class ReviewActivityTests(unittest.TestCase):
    head = "b" * 40

    def test_only_authenticated_current_head_activity_delays_collection(self):
        item = {"commit_sha": self.head, "status": "running", "has_any_findings": None,
                "has_unresolved_findings": None}
        state = {"code_review": item, "security_review": item}
        comment = {"id": 8, "user": {"node_id": "BOT_kgDOC98s_g"},
                   "body": "<!-- codex-pull-request-review-summary -->\n"
                           f"<!-- codex-review-state:v1 {json.dumps(state)} -->"}
        check = {"app": {"id": 4356270}, "head_sha": self.head, "status": "completed"}
        def read(path):
            return [comment] if path.startswith("issues/7/comments?") else {"check_runs": [check]}
        self.assertTrue(review_activity(7, self.head, read))
        self.assertFalse(review_activity(7, "c" * 40, read))
        comment["user"]["node_id"] = "unrelated"
        self.assertFalse(review_activity(7, self.head, read))
        check["status"] = "in_progress"
        self.assertTrue(review_activity(7, self.head, read))
        check["app"]["id"] = 1
        self.assertFalse(review_activity(7, self.head, read))

    def test_two_idle_samples_or_deadline_and_optional_failure(self):
        for signals, expected in (([False, True, False, False], 45), ([True] * 12, 180),
                                  ([ValueError("optional endpoint unavailable")], 0)):
            with self.subTest(expected=expected), patch("automation.review_smoke.review_activity", side_effect=signals):
                elapsed = []
                wait_for_review_activity(7, self.head, Mock(), clock=lambda: sum(elapsed), sleep=elapsed.append)
                self.assertEqual(sum(elapsed), expected)


class OwnerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.f = f = Fixture()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.files = StageFiles(Path(self.temp.name))
        self.clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        for key in ("bounded_account_evidence", "isolation_evidence", "absolute_input_bound_evidence"):
            f.config[key] = review.digest(key)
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
        def ledger_request(method, path, body):
            if (method, path) == ("GET", f"repos/{f.host}/contents/review-approval.json?ref={f.oid}"):
                data = json.dumps(self.record).encode()
                return {"type": "file", "size": len(data), "encoding": "base64",
                        "content": base64.b64encode(data).decode()}
            return f.ledger_api(method, path, body)

        self.ledger = PrivateLedger(ledger_request, host=f.host, pool="one")
        self.viewer = {"id": "independent", "login": "fixture-publisher"}

    def run_stages(self, *stages):
        f = self.f
        def send(host, method, path, headers, body):
            self.assertEqual(host, "api.github.com")
            path = path.removeprefix("/")
            if method == "POST" and path == "graphql" and body == IDENTITY_QUERY:
                return {"data": {"viewer": self.viewer}}
            return f.publisher(method, path, body)
        publisher = github_transport("fixture", role="publisher", repository=review.REPOSITORY, send=send)
        def current():
            return snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        for stage in stages:
            services = {
                "prepare": {"current": current}, "identity": {"publisher": publisher},
                "reserve": {"ledger": self.ledger}, "refresh": {"current": current},
                "infer": {"provider_for": lambda workspace_id: f.model, "read": f.api.__getitem__},
                "settle": {"ledger": self.ledger}, "publish": {"current": current, "publisher": publisher}
            }[stage]
            execute(stage, files=self.files, config=f.config, clock=self.clock, **services)

    def pin_workspace(self, workspace_id):
        self.f.config["anthropic_workspace_digest"] = review.digest(workspace_id)
        self.record["anthropic_workspace_id"] = workspace_id
        self.record["config_digest"] = review.digest(self.f.config)

    def standing(self):
        self.f.api["git/ref/heads/main"] = {"object": {"sha": self.f.base}}
        for field in ("pr", "base", "head"):
            del self.record[field]
        self.record.update(scope="eligible-prs", maximum_review_microusd=2_250_000)

    def ledger_stage(self, name, *, automatic=True):
        return execute(name, files=self.files, config=self.f.config, clock=self.clock,
                       ledger=self.ledger, automatic=automatic)

    def owner_pilot(self):
        self.f.config["mode"] = "owner-pilot"
        self.record.update(scope="revision", maximum_review_microusd=2_250_000,
                           config_digest=review.digest(self.f.config))
        self.f.api["git/ref/heads/main"] = {"object": {"sha": self.f.base}}

    def test_owner_pilot_revalidates_exact_grant_and_limit_before_reserving(self):
        f = self.f
        prior_digest = self.record["config_digest"]
        self.owner_pilot()
        self.run_stages("prepare", "identity")
        for stage in ("authorize", "reserve"):
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "owner dispatch"):
                self.ledger_stage(stage)
        for changes in ({"scope": "eligible-prs"}, {"scope": None}, {"maximum_review_microusd": 2_250_001},
                        {"base": "e" * 40}, {"config_digest": prior_digest}):
            with self.subTest(changes=changes), patch.dict(self.record, changes):
                with self.assertRaises(ValueError):
                    self.ledger_stage("authorize", automatic=False)
        self.assertTrue(self.ledger_stage("authorize", automatic=False))
        with patch.dict(self.record, scope="eligible-prs"), self.assertRaisesRegex(ValueError, "exact revision"):
            self.ledger_stage("reserve", automatic=False)
        for stage in ("authorize", "reserve"):
            with self.subTest(stage=stage), patch.dict(f.config, input_price_per_million_microusd=20_000_000_000):
                with self.assertRaisesRegex(ValueError, "per-review"):
                    self.ledger_stage(stage, automatic=False)
        self.assertEqual((f.entries, f.model_calls), ({}, 0))
        self.run_stages(*REVIEW_STAGES[2:])
        self.assertEqual((len(f.entries), f.model_calls, len(f.posts)), (1, 1, 2))

    def test_owner_pilot_cannot_reserve_against_replaced_approval_snapshot(self):
        self.owner_pilot()
        self.assert_replaced_approval_blocks_reservation(automatic=False)

    def test_automatic_review_cannot_reserve_against_replaced_approval_snapshot(self):
        self.standing()
        self.assert_replaced_approval_blocks_reservation(automatic=True)

    def test_automatic_review_tolerates_unrelated_budget_update_before_reservation(self):
        self.standing()
        self.run_stages("prepare", "identity")
        self.assertTrue(self.ledger_stage("authorize"))
        approval = self.ledger.approval
        other = {"month": "2026-12", "maximum": 1000, "actual": 1000, "price_version": "fixture"}

        def book_other_review(**kwargs):
            result = approval(**kwargs)
            self.ledger.change(lambda entries: {**entries, "a" * 64: other})
            return result

        with patch.object(self.ledger, "approval", side_effect=book_other_review):
            self.ledger_stage("reserve")
        self.assertTrue(self.files.get("held")["fresh"])
        self.assertEqual(self.f.entries["a" * 64], other)
        self.assertEqual(len(self.f.entries), 2)

    def assert_replaced_approval_blocks_reservation(self, *, automatic):
        self.run_stages("prepare", "identity")
        self.assertTrue(self.ledger_stage("authorize", automatic=automatic))
        approval = self.ledger.approval

        def replaced(**kwargs):
            result = approval(**kwargs)
            self.record["valid_until"] = "2026-11-30T00:00:00+00:00"
            self.f.oid = "2" * 40
            return result

        with patch.object(self.ledger, "approval", side_effect=replaced):
            with self.assertRaisesRegex(ValueError, "owner approval changed"):
                self.ledger_stage("reserve", automatic=automatic)
        self.assertEqual((self.f.entries, self.f.model_calls), ({}, 0))

    def test_exact_approval_consumes_the_revision_even_after_incomplete_settlement(self):
        f = self.f
        f.api["git/ref/heads/main"] = {"object": {"sha": f.base}}
        model = f.model

        def truncated(*args):
            response = model(*args)
            response["stop_reason"] = "max_tokens"
            return response

        f.model = truncated
        self.run_stages("prepare", "identity", "reserve", "refresh", "infer")
        with self.assertRaisesRegex(ValueError, "max_tokens"):
            self.run_stages("settle")
        first = self.files.get("packet")
        with tempfile.TemporaryDirectory() as directory:
            self.files = StageFiles(Path(directory))
            self.run_stages("prepare", "identity", "reserve")
            self.assertFalse(self.files.get("held")["fresh"])
            f.pr["comments"] = 1
            f.api["issues/7/comments" + f.page] = [
                {"id": 5, "user": {"node_id": "author"}, "body": "Additional review context."}
            ]
        with tempfile.TemporaryDirectory() as directory:
            self.files = StageFiles(Path(directory))
            self.run_stages("prepare", "identity")
            self.assertNotEqual(first["identifier"], self.files.get("packet")["identifier"])
            self.assertFalse(self.ledger_stage("authorize", automatic=False))
            with self.assertRaisesRegex(ValueError, "revision"):
                self.run_stages("reserve")
        self.assertEqual((len(f.entries), f.model_calls, f.posts), (1, 1, []))

    def test_pilot_opens_standing_grant_only_after_github_readback_and_settlement(self):
        self.standing()
        self.run_stages("prepare")
        self.assertTrue(self.ledger_stage("authorize"))
        self.run_stages("identity", "reserve", "refresh", "infer", "settle")
        original = self.files.get("packet")
        fresh_head = dict(original, identifier="c" * 64, manifest={**original["manifest"], "head": "e" * 40})
        with patch.object(self.files, "get", return_value=fresh_head):
            self.assertFalse(self.ledger_stage("authorize"))
        with self.assertRaises(FileNotFoundError):
            self.ledger_stage("record-pilot")
        self.run_stages("publish")
        self.ledger_stage("record-pilot")
        self.ledger_stage("record-pilot")
        self.assertTrue(self.f.entries[original["identifier"]]["published"])
        with patch.object(self.files, "get", return_value=fresh_head), patch.object(self.files, "put"):
            self.assertTrue(self.ledger_stage("authorize"))
        with patch.object(self.files, "get", return_value={**original, "identifier": "f" * 64}):
            self.assertFalse(self.ledger_stage("authorize"))
        self.assertEqual(self.f.model_calls, 1)

    def test_standing_claim_is_rechecked_inside_the_budget_write(self):
        self.standing()
        self.run_stages("prepare", "identity")
        self.assertTrue(self.ledger_stage("authorize"))
        self.f.entries["a" * 64] = {"pilot_grant": review.digest(self.record), "actual": None,
                                    "maximum": 100, "month": "2026-12", "price_version": "test"}
        with self.assertRaisesRegex(ValueError, "pilot"):
            self.ledger_stage("reserve")
        self.assertEqual(self.f.model_calls, 0)

    def test_exhausted_output_is_settled_once_without_publishing_or_unlocking_the_pilot(self):
        self.standing()
        f = self.f
        f.config.update(input_token_bound=100_000, output_token_limit=4096)
        self.record["config_digest"] = review.digest(f.config)
        model = f.model

        def truncated(*args):
            response = model(*args)
            response.update(stop_reason="max_tokens",
                            content=[{"type": "thinking", "thinking": "private-truncated", "signature": "fixture"}],
                            usage={"input_tokens": 70_000, "output_tokens": 4096, "service_tier": "standard"})
            return response

        f.model = truncated
        for _ in range(2):
            with tempfile.TemporaryDirectory() as directory:
                self.files = StageFiles(Path(directory))
                self.run_stages("prepare")
                packet = self.files.get("packet")
                self.assertTrue(self.ledger_stage("authorize"))
                self.run_stages("identity", "reserve", "refresh", "infer")
                with self.assertRaisesRegex(ValueError, "max_tokens"):
                    self.run_stages("settle")
                with self.assertRaises(FileNotFoundError):
                    self.run_stages("publish")
                with self.assertRaises(FileNotFoundError):
                    self.ledger_stage("record-pilot")
        key, entry = next(iter(f.entries.items()))
        self.assertEqual((entry["actual"], f.model_calls, f.posts), (180_960, 1, []))
        receipt = self.ledger.load(key)
        self.assertEqual(receipt["incomplete_reason"], "max_tokens")
        self.assertNotIn("output", receipt)
        self.assertNotIn("private-truncated", json.dumps(receipt))
        self.assertNotIn("published", entry)
        new_head = dict(packet, identifier="c" * 64, manifest={**packet["manifest"], "head": "e" * 40})
        with patch.object(self.files, "get", return_value=new_head):
            self.assertFalse(self.ledger_stage("authorize"))

    def test_invalid_provider_review_is_diagnosed_after_private_settlement(self):
        f = self.f
        f.config.update(input_token_bound=100_000, output_token_limit=14_000)
        self.owner_pilot()
        model = f.model

        def incorrect_coverage(*args):
            response = model(*args)
            output = json.loads(response["content"][0]["text"])
            output["coverage"] = ["private-fixture-invalid-path.md"]
            response["content"][0]["text"] = json.dumps(output)
            response["usage"].update(input_tokens=16_396, output_tokens=3_056)
            return response

        f.model = incorrect_coverage
        log = StringIO()
        with redirect_stdout(log):
            self.run_stages(*REVIEW_STAGES[:5])
            with self.assertRaisesRegex(ValueError, r"^Review incomplete \(invalid_review/path_coverage\)\.$"):
                self.run_stages("settle")
        key, entry = next(iter(f.entries.items()))
        receipt = self.ledger.load(key)
        self.assertEqual(receipt["invalid_review_reason"], "path_coverage")
        self.assertEqual((entry["actual"], f.model_calls, f.posts), (63_352, 1, []))
        self.assertNotIn("private-fixture-invalid-path.md", log.getvalue() + json.dumps(entry))
        with self.assertRaises(FileNotFoundError):
            self.run_stages("publish")

        # A receipt already written by the previous controller carries no detailed reason.
        del f.entries[key]["receipt"]["invalid_review_reason"]
        oid = f.oid
        with tempfile.TemporaryDirectory() as directory:
            self.files = StageFiles(Path(directory))
            self.run_stages(*REVIEW_STAGES[:5])
            with self.assertRaisesRegex(ValueError, r"^Review incomplete \(invalid_review\)\.$"):
                self.run_stages("settle")
        self.assertEqual((f.oid, f.model_calls, f.posts), (oid, 1, []))

    def test_automatic_work_rejects_revision_only_grant_and_excess_cost(self):
        self.run_stages("prepare", "identity")
        self.assertFalse(self.ledger_stage("authorize"))
        with self.assertRaisesRegex(ValueError, "not authorized"):
            self.ledger_stage("reserve")
        self.standing()
        self.f.config["input_price_per_million_microusd"] = 20_000_000_000
        self.record["config_digest"] = review.digest(self.f.config)
        with self.assertRaisesRegex(ValueError, "per-review"):
            self.ledger_stage("reserve")
        self.assertEqual(self.f.entries, {})

    def test_missing_inline_readback_does_not_confirm_the_pilot(self):
        self.standing()
        finding = {"path": self.f.path, "side": "RIGHT", "line": 1, "severity": "P1",
                   "title": "Authorization", "scenario": "A guest requests a change",
                   "impact": "The change is accepted", "expected_behavior": "Reject the change"}
        model = self.f.model
        def report(*args):
            response = model(*args)
            text = response["content"][0]
            text["text"] = json.dumps({**json.loads(text["text"]), "findings": [finding]})
            return response
        self.f.model = report
        self.run_stages("prepare", "identity", "reserve", "refresh", "infer", "settle")
        with self.assertRaisesRegex(ValueError, "inline"):
            self.run_stages("publish")
        with self.assertRaises(FileNotFoundError):
            self.ledger_stage("record-pilot")
        packet, receipt = self.files.get("packet"), self.files.get("settled")
        comment = {"id": 8, "user": {"node_id": "independent"}, "commit_id": self.f.head, "pull_request_review_id": 1,
                   "path": self.f.path, "side": "RIGHT", "line": 1, "body": finding_body(finding)}
        self.f.api["pulls/7/comments" + self.f.page] = [
            comment, {**comment, "id": 9, "in_reply_to_id": 8, "body": "Fixed."},
            {**comment, "id": 10, "pull_request_review_id": 2}]
        evidence = publication_evidence(self.f.config, packet, receipt)
        verify_publication(self.f.api.__getitem__, packet, receipt, "independent", evidence=evidence)
        self.f.api["pulls/7/comments" + self.f.page][0]["line"] = 2
        with self.assertRaisesRegex(ValueError, "inline"):
            verify_publication(self.f.api.__getitem__, packet, receipt, "independent", evidence=evidence)

    def prepare_cli_inference(self, directory):
        now = datetime.now(timezone.utc)
        self.clock = lambda: now
        self.record.update(valid_from=(now - timedelta(minutes=1)).isoformat(),
                           valid_until=(now + timedelta(minutes=1)).isoformat())
        self.f.api["git/ref/heads/main"] = {"object": {"sha": self.f.base}}
        self.files = StageFiles(Path(directory) / "caravan-review-1-1")
        self.f.entries.clear()
        self.run_stages("prepare", "identity", "reserve", "refresh")

    def cli_infer(self, directory, github_send, provider_send, *, automatic=False):
        env = dict(GITHUB_REPOSITORY=review.REPOSITORY, GITHUB_REF="refs/heads/main",
                   GITHUB_WORKFLOW_REF=review.REPOSITORY + "/.github/workflows/review-smoke.yml@refs/heads/main",
                   GITHUB_SHA=self.f.base, GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1", RUNNER_TEMP=directory,
                   ANTHROPIC_API_KEY="fixture-provider", METADATA_TOKEN="fixture-github")
        if automatic:
            env.update(GITHUB_EVENT_NAME="workflow_run", VALIDATED_PR_NUMBER="7")
        else:
            env.update(GITHUB_EVENT_NAME="workflow_dispatch", PR_NUMBER="7",
                       GITHUB_ACTOR=review.OWNER, GITHUB_TRIGGERING_ACTOR=review.OWNER)
        with (patch("automation.review_smoke.os") as process_os,
              patch("automation.review_smoke.read_policy", return_value=self.f.config),
              patch("automation.review_smoke.github_transport", side_effect=partial(github_transport, send=github_send)),
              patch("automation.review_smoke.messages_transport",
                    side_effect=partial(messages_transport, send=provider_send))):
            process_os.environ = env
            cli(["infer"])

    def test_cli_sends_two_authenticated_reads_then_one_isolated_provider_request(self):
        workspace_id = "wrkspc_SyntheticApproved12345"
        endpoints = []

        def github_send(host, method, path, headers, body):
            endpoints.append((host, method, path))
            self.assertEqual(headers["Authorization"], "Bearer fixture-github")
            self.assertNotIn("anthropic-workspace-id", headers)
            self.assertIsNone(body)
            return self.f.api[path.removeprefix(f"/repos/{review.REPOSITORY}/")]

        def provider_send(host, method, path, headers, body):
            endpoints.append((host, method, path))
            self.assertEqual(headers["Authorization"], "Bearer fixture-provider")
            self.assertEqual(headers.get("anthropic-workspace-id"), workspace)
            return self.f.model(path, headers, body)

        identifiers = []
        for workspace in (None, workspace_id):
            with self.subTest(pinned=workspace is not None), tempfile.TemporaryDirectory() as directory:
                if workspace is not None:
                    self.standing()
                    self.pin_workspace(workspace)
                self.prepare_cli_inference(directory)
                self.cli_infer(directory, github_send, provider_send, automatic=workspace is not None)
                receipt = self.files.get("response")
                identifiers.append(receipt["fingerprint"])
                self.assertNotIn(workspace_id, str(receipt))
        self.assertEqual(endpoints, [
            ("api.github.com", "GET", f"/repos/{review.REPOSITORY}/pulls/7"),
            ("api.github.com", "GET", f"/repos/{review.REPOSITORY}/git/ref/heads/main"),
            ("api.anthropic.com", "POST", "/v1/messages"),
        ] * 2)
        self.assertNotEqual(*identifiers)

    def test_cli_aborts_before_provider_on_metadata_error_or_stale_revision(self):
        self.standing()
        for case, reason in (
                ("http_status", "infer_pre_dispatch_github_metadata (HTTP 403)"),
                ("untrusted_error", "infer_pre_dispatch_github_metadata"),
                ("moved_head", "infer_pre_dispatch_validation"),
                ("moved_main", "infer_pre_dispatch_validation")):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                self.prepare_cli_inference(directory)
                connection = Mock()
                connection.getresponse.return_value.status = 403

                def github_send(host, method, path, headers, body):
                    endpoint = path.removeprefix(f"/repos/{review.REPOSITORY}/")
                    if case == "http_status" and endpoint == "git/ref/heads/main":
                        return json_request(host, method, path, headers, body, connect=lambda *a, **k: connection)
                    if case == "untrusted_error":
                        raise ValueError("remote service returned HTTP 403 with sensitive details")
                    if case == "moved_head" and endpoint == "pulls/7":
                        return {**self.f.pr, "head": {**self.f.pr["head"], "sha": "e" * 40}}
                    if case == "moved_main" and endpoint == "git/ref/heads/main":
                        return {"object": {"sha": "e" * 40}}
                    return self.f.api[endpoint]

                provider_send = Mock()
                log = StringIO()
                with redirect_stdout(log), self.assertRaises(SystemExit) as stopped:
                    self.cli_infer(directory, github_send, provider_send, automatic=True)
                self.assertEqual(str(stopped.exception),
                                 f"{reason}. This invocation stopped before the provider request. "
                                 "Reservation retained; no automatic retry.")
                self.assertNotIn("Sending the reserved provider request.", log.getvalue())
                self.assertFalse((self.files.path / "dispatch-started").exists())
                self.assertIsNone(next(iter(self.f.entries.values()))["actual"])
                connection.getresponse.return_value.read.assert_not_called()
                provider_send.assert_not_called()

    def test_cli_provider_error_does_not_claim_a_pre_dispatch_stop(self):
        self.standing()
        for error in (TimeoutError("fixture response lost"), ValueError("remote service returned HTTP 503")):
            with self.subTest(error=type(error)), tempfile.TemporaryDirectory() as directory:
                self.prepare_cli_inference(directory)

                def github_send(host, method, path, headers, body):
                    return self.f.api[path.removeprefix(f"/repos/{review.REPOSITORY}/")]

                provider_send = Mock(side_effect=error)
                log = StringIO()
                with redirect_stdout(log), self.assertRaises(SystemExit) as stopped:
                    self.cli_infer(directory, github_send, provider_send, automatic=True)
                self.assertEqual(str(stopped.exception),
                                 "Review stage stopped. Verify the trusted evidence and reservation; no automatic retry.")
                self.assertIn("Sending the reserved provider request.", log.getvalue())
                self.assertTrue((self.files.path / "dispatch-started").exists())
                self.assertIsNone(next(iter(self.f.entries.values()))["actual"])
                provider_send.assert_called_once()

    def test_workspace_pin_must_match_private_approval_before_reserve(self):
        approved = "wrkspc_SyntheticApproved12345"
        f = self.f
        for expected, supplied, message in (
                (None, approved, "workspace"),
                ("bad-digest", approved, "workspace"),
                (review.digest(approved), None, "workspace"),
                (review.digest(approved), "wrkspc_WrongWorkspace123456", "workspace"),
                (review.digest(approved + "\n"), approved + "\n", "workspace")):
            with self.subTest(expected=expected, supplied=supplied), tempfile.TemporaryDirectory() as directory:
                self.files = StageFiles(Path(directory))
                if expected is None:
                    f.config.pop("anthropic_workspace_digest", None)
                else:
                    f.config["anthropic_workspace_digest"] = expected
                self.record["config_digest"] = review.digest(f.config)
                if supplied is not None:
                    self.record["anthropic_workspace_id"] = supplied
                else:
                    self.record.pop("anthropic_workspace_id", None)
                with self.assertRaisesRegex(ValueError, message):
                    self.run_stages("prepare", "identity", "reserve")
        self.assertEqual((f.entries, f.model_calls), ({}, 0))

    def test_workspace_cannot_switch_after_prepare(self):
        self.pin_workspace("wrkspc_SyntheticApproved12345")
        self.run_stages("prepare", "identity")
        self.pin_workspace("wrkspc_WrongWorkspace123456")
        with self.assertRaisesRegex(ValueError, "workspace changed after preparation"):
            self.run_stages("reserve")
        self.assertFalse(self.f.entries)

    def test_workspace_cannot_switch_after_reserve(self):
        f = self.f
        self.pin_workspace("wrkspc_SyntheticApproved12345")
        f.api["git/ref/heads/main"] = {"object": {"sha": f.base}}
        self.run_stages("prepare", "identity", "reserve", "refresh")
        self.record["anthropic_workspace_id"] = "wrkspc_WrongWorkspace123456"
        (self.files.path / "approval").unlink()
        self.files.put("approval", self.record)
        with self.assertRaisesRegex(ValueError, "infer_pre_dispatch_validation"):
            self.run_stages("infer")
        self.pin_workspace("wrkspc_WrongWorkspace123456")
        (self.files.path / "approval").unlink()
        self.files.put("approval", self.record)
        with self.assertRaisesRegex(ValueError, "workspace changed after preparation"):
            self.run_stages("infer")
        self.assertEqual(f.model_calls, 0)
        self.assertIsNone(next(iter(f.entries.values()))["actual"])

    def test_workspace_transport_rejects_bad_ids_and_request_overrides(self):
        sent = []

        def send(*args):
            sent.append(args)

        for workspace_id in ("", "wrkspc_", "invalid", "wrkspc_a\r\nInjected", 123):
            with self.subTest(workspace_id=workspace_id), self.assertRaisesRegex(ValueError, "workspace"):
                messages_transport("fixture-key", workspace_id=workspace_id, send=send)
        post = messages_transport("fixture-key", workspace_id="wrkspc_SyntheticApproved12345", send=send)
        for header in ("anthropic-workspace-id", "Anthropic-Workspace-Id"):
            with self.subTest(header=header), self.assertRaises(ValueError):
                post("/v1/messages", {"anthropic-version": "2026-10-21", header: "wrkspc_WrongWorkspace123456"},
                     {"stream": False})
        self.assertEqual(sent, [])

    def test_isolated_stages_and_duplicate_dispatch(self):
        self.f.api["git/ref/heads/main"] = {"object": {"sha": self.f.base}}
        self.run_stages(*REVIEW_STAGES)
        self.assertEqual(self.f.model_calls, 1)
        self.assertEqual(len(self.f.posts), 2)
        with tempfile.TemporaryDirectory() as second:
            self.files = StageFiles(Path(second))
            self.run_stages(*REVIEW_STAGES)
        self.assertEqual(self.f.model_calls, 1)
        self.assertEqual(len(self.f.posts), 2)

    def settle_review(self):
        f = self.f
        f.api["git/ref/heads/main"] = {"object": {"sha": f.base}}
        self.run_stages(*REVIEW_STAGES[:-1])
        return self.files.get("packet")["identifier"]

    def interrupt_publication(self, method, endpoint, *, write_committed):
        publish = self.f.publisher
        target = f"repos/{review.REPOSITORY}/{endpoint}"

        def request(verb, path, body):
            if (verb, path) == (method, target):
                if write_committed:
                    publish(verb, path, body)
                raise TimeoutError("publication response lost")
            return publish(verb, path, body)

        with patch.object(self.f, "publisher", side_effect=request):
            with self.assertRaisesRegex(TimeoutError, "publication response lost"):
                self.run_stages("publish")

    def assert_publication_recovers(self, method, endpoint, *, write_committed):
        f = self.f
        reviews = f.api["pulls/7/reviews" + f.page]
        summaries = f.api["issues/7/comments" + f.page]
        previous_summary = SUMMARY_MARKER + "<!-- caravan-review:" + "e" * 64 + " -->\nPrevious review"
        if method == "PATCH":
            summaries.append({"id": 2, "user": {"node_id": f.config["publisher_id"]}, "body": previous_summary})
            f.pr["comments"] = 1

        key = self.settle_review()
        settled_oid, receipt = f.oid, self.ledger.load(key)
        self.interrupt_publication(method, endpoint, write_committed=write_committed)
        self.assertEqual([row["commit_id"] for row in reviews], [f.head])
        expected_summary = SUMMARY_MARKER + reviews[0]["body"]
        if write_committed and endpoint != "pulls/7/reviews":
            self.assertEqual([row["body"] for row in summaries], [expected_summary])
        else:
            self.assertEqual([row["body"] for row in summaries], [previous_summary] if method == "PATCH" else [])

        with tempfile.TemporaryDirectory() as retry:
            self.files = StageFiles(Path(retry))
            self.run_stages(*REVIEW_STAGES)
            self.assertEqual(self.files.get("packet")["identifier"], key)

        self.assertEqual(f.model_calls, 1)
        self.assertEqual({key: entry["actual"] for key, entry in f.entries.items()}, {key: 180})
        self.assertEqual(f.oid, settled_oid)
        self.assertEqual(self.ledger.load(key), receipt)
        self.assertEqual([row["commit_id"] for row in reviews], [f.head])
        self.assertTrue(reviews[0]["body"].startswith(f"<!-- caravan-review:{key} -->\n"))
        self.assertEqual([(row["id"], row["body"]) for row in summaries], [(2, expected_summary)])
        summary_write = ("PATCH", endpoint) if method == "PATCH" else ("POST", "issues/7/comments")
        self.assertEqual([(verb, path) for verb, path, _ in f.posts],
                         [("POST", "pulls/7/reviews"), summary_write])

    def test_retry_after_review_confirmation_is_lost(self):
        self.assert_publication_recovers("POST", "pulls/7/reviews", write_committed=True)

    def test_retry_after_summary_creation_did_not_commit(self):
        self.assert_publication_recovers("POST", "issues/7/comments", write_committed=False)

    def test_retry_after_summary_creation_confirmation_is_lost(self):
        self.assert_publication_recovers("POST", "issues/7/comments", write_committed=True)

    def test_retry_after_summary_update_did_not_commit(self):
        self.assert_publication_recovers("PATCH", "issues/comments/2", write_committed=False)

    def test_retry_after_summary_update_confirmation_is_lost(self):
        self.assert_publication_recovers("PATCH", "issues/comments/2", write_committed=True)

    def test_retry_cannot_summarize_old_review_after_head_moves(self):
        f = self.f
        key = self.settle_review()
        settled_oid = f.oid
        self.interrupt_publication("POST", "pulls/7/reviews", write_committed=True)
        publish = f.publisher
        old_head = f.head
        comment_list = f"repos/{review.REPOSITORY}/issues/7/comments{f.page}"

        def request(method, path, body):
            result = publish(method, path, body)
            if (method, path) == ("GET", comment_list):
                f.pr["head"]["sha"] = "f" * 40
            return result

        with patch.object(f, "publisher", side_effect=request):
            with self.assertRaisesRegex(ValueError, "publication revision or context changed"):
                self.run_stages("publish")
        self.assertNotEqual(f.pr["head"]["sha"], old_head)
        with self.assertRaisesRegex(ValueError, "publication revision or context changed"):
            self.run_stages("publish")

        self.assertEqual([row["commit_id"] for row in f.api["pulls/7/reviews" + f.page]], [old_head])
        self.assertEqual(f.api["issues/7/comments" + f.page], [])
        self.assertEqual([(verb, path) for verb, path, _ in f.posts], [("POST", "pulls/7/reviews")])
        self.assertEqual(f.model_calls, 1)
        self.assertEqual({key: entry["actual"] for key, entry in f.entries.items()}, {key: 180})
        self.assertEqual(f.oid, settled_oid)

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
                invalid = False if "verified" in field else "2020-01-01T00:00:00+00:00"
                with patch.dict(self.record, {field: invalid}), self.assertRaises(ValueError):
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
