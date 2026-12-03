import base64
from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha1
from io import StringIO
import json
import unittest
from unittest.mock import patch

from automation import review, review_verify
from automation.review_adapters import PrivateLedger
from test_review_attempt import Fixture


class VerifyReviewTests(unittest.TestCase):
    def setUp(self):
        self.f = f = Fixture()
        self.governance = {
            "gates.json": dict(project_state="running", active_gate="G01", completed_gates=["G00"],
                               eligible_issues=["MMO-G01-01"], suspended_gate=None, resume_target=None),
            "issues.json": {"issues": [{"github_issue_number": 1, "id": "MMO-G01-01", "gate": "G01"}]},
            "review-policy.json": f.config,
        }
        f.api["git/ref/heads/main"] = {"object": {"sha": f.base}}
        f.api["actions/workflows/pr-validation.yml"] = {"id": 9, "path": review.WORKFLOW, "state": "active"}
        run = {"id": 100, "run_attempt": 1, "workflow_id": 9, "event": "pull_request",
               "status": "completed", "conclusion": "success", "repository": f.repo, "head_repository": f.repo,
               "path": review.WORKFLOW, "head_sha": f.head, "pull_requests": [
                   {"number": 7, "base": {"sha": f.base}, "head": {"sha": f.head}}]}
        f.api[f"actions/workflows/pr-validation.yml/runs?event=pull_request&head_sha={f.head}&per_page=100"] = {
            "total_count": 1, "workflow_runs": [run]}
        f.api["actions/runs/100"] = run
        self.jobs = [{"name": n, "status": "completed", "conclusion": "success", "head_sha": f.head}
                     for n in ("automation-tests", "policy-check")]
        f.api["actions/runs/100/attempts/1/jobs?per_page=100"] = {"total_count": 2, "jobs": self.jobs}
        for sha in (f.base, f.head):
            f.api[f"contents/{review.WORKFLOW}?ref={sha}"] = {"sha": "c" * 40}
        self.ledger_calls = []
        self.ledger_reader = review_verify.ledger_reader(f.host, self.read)
        self.ledger = PrivateLedger(self.ledger_reader, host=f.host, pool=f.config["pool"])

    def read(self, path, *, repository=review.REPOSITORY):
        if repository == review.REPOSITORY:
            return self.f.api[path]
        self.assertEqual(repository, self.f.host)
        self.ledger_calls.append(path)
        endpoint = f"repos/{repository}" + (f"/{path}" if path else "")
        return self.f.ledger_api("GET", endpoint, None)

    def prepare(self, *, findings=()):
        f = self.f

        def result(response):
            block = response["content"][0]
            block["text"] = json.dumps({**json.loads(block["text"]), "findings": list(findings)})

        identifier = f.run(change_response=result)
        f.entries[identifier]["receipt"] = f.receipts[identifier]
        f.api["pulls/7/comments" + f.page] = [
            {**comment, "id": 20 + i, "user": {"node_id": "independent"},
             "commit_id": f.head, "pull_request_review_id": 1}
            for i, comment in enumerate(f.posts[0][2]["comments"])]
        f.pr["review_comments"] = len(findings)
        return identifier

    def verify(self, read=None):
        return review_verify.verify_current_review(7, self.f.base, self.governance,
                                                   read=read or self.f.api.__getitem__, ledger=self.ledger)

    def test_cli_uses_only_reads_and_returns_verified_head(self):
        f = self.f
        f.config["ledger_host"] = "sha256:" + review.digest(f.host)
        identifier = self.prepare()
        for name, value in self.governance.items():
            path = f"governance/{name}"
            data = json.dumps(value).encode()
            oid = sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            for tree_id in ("c" * 40, "d" * 40):
                f.api[f"git/trees/{tree_id}?recursive=1"]["tree"].append(
                    {"path": path, "type": "blob", "mode": "100644", "sha": oid, "size": len(data)})
            f.api[f"git/blobs/{oid}"] = {"sha": oid, "size": len(data), "encoding": "base64",
                                        "content": base64.b64encode(data).decode()}

        output = StringIO()
        with patch("automation.review_verify.get_json", side_effect=self.read), \
             patch("automation.review_verify.os.environ", {"REVIEW_LEDGER_HOST": f.host}), \
             redirect_stdout(output):
            self.assertEqual(review_verify.main(["7"]), 0)
        with patch("automation.review_verify.get_json", side_effect=self.read), \
             patch("automation.review_verify.os.environ", {"REVIEW_LEDGER_HOST": "other/budget"}), \
             redirect_stdout(StringIO()) as blocked:
            self.assertEqual(review_verify.main(["7"]), 2)
            self.assertIn("trusted binding", json.loads(blocked.getvalue())["reason"])
        self.assertEqual(json.loads(output.getvalue()),
                         {"state": "verified", "base": f.base, "head": f.head, "fingerprint": identifier,
                          "review_id": 1, "pull_request": 7})
        self.assertEqual((f.model_calls, len(f.posts), len(self.ledger_calls)), (1, 2, 6))
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.ledger_reader("POST", "graphql", {"query": "mutation {}"})
        with self.assertRaisesRegex(ValueError, "unexpected private ledger endpoint"):
            self.ledger_reader("GET", f"repos/{f.host}/contents/review-approval.json", None)
        with self.assertRaisesRegex(ValueError, "unexpected private ledger repository"):
            self.ledger_reader("GET", "repos/other/budget", None)

    def test_wrong_or_incomplete_budget_evidence_blocks_verification(self):
        identifier = self.prepare()
        entries = deepcopy(self.f.entries)
        for key, value in (("actual", None), ("actual", 179), ("price_version", "other-rate"),
                           ("receipt", None), ("receipt", {"incomplete_reason": "max_tokens"}),
                           ("revision", [7, self.f.base, "e" * 40])):
            with self.subTest(key=key, value=value):
                self.f.entries = deepcopy(entries)
                self.f.entries[identifier][key] = value
                with self.assertRaises(ValueError):
                    self.verify()
        for key, value in (("fingerprint", "f" * 64), ("model", "other-model"), ("month", "2026-11"),
                           ("at", "2026-11-30T23:59:59+00:00"), ("usage", {})):
            with self.subTest(receipt_field=key):
                self.f.entries = deepcopy(entries)
                self.f.entries[identifier]["receipt"][key] = value
                with self.assertRaises(ValueError):
                    self.verify()
        self.f.entries = {}
        with self.assertRaisesRegex(ValueError, "no private reservation"):
            self.verify()

    def test_changed_prompt_policy_or_context_cannot_reuse_receipt(self):
        self.prepare()
        with patch("automation.review_attempt.PROMPT", "different prompt"), \
             self.assertRaisesRegex(ValueError, "fingerprint"):
            self.verify()
        next_version = self.f.config["prompt_version"] + 1
        with patch.dict(self.f.config, prompt_version=next_version), self.assertRaisesRegex(ValueError, "fingerprint"):
            self.verify()
        with patch.dict(self.f.pr, title="Edited"), self.assertRaisesRegex(ValueError, "fingerprint"):
            self.verify()

    def test_only_status_dashboard_updates_preserve_the_settled_receipt(self):
        key = self.prepare()
        f = self.f
        settled = deepcopy(f.entries)
        item = {"commit_sha": f.head, "status": "running", "has_any_findings": None,
                "has_unresolved_findings": None}
        states = {"code_review": item, "security_review": dict(item)}
        header = "<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 "
        row = {"id": 80, "user": {"node_id": "BOT_kgDOC98s_g"}}
        f.api["issues/7/comments" + f.page].append(row)
        f.pr["comments"] += 1
        for status in ("running", "completed"):
            item.update(status=status, has_any_findings=False, has_unresolved_findings=False)
            row["body"] = header + json.dumps(states) + " -->\nStatus: " + status
            self.assertEqual(self.verify()["fingerprint"], key)

        clean_dashboard = row["body"]
        item["has_any_findings"] = True
        for actor, body in (("other-bot", clean_dashboard),
                            ("BOT_kgDOC98s_g", "Review comment with new evidence"),
                            ("BOT_kgDOC98s_g", header + "malformed -->"),
                            ("BOT_kgDOC98s_g", header + json.dumps(states) + " -->")):
            row.update(user={"node_id": actor}, body=body)
            with self.subTest(actor=actor, body=body), self.assertRaisesRegex(ValueError, "current review fingerprint"):
                self.verify()
            with self.assertRaisesRegex(ValueError, "revision already claimed"):
                f.run()
            self.assertEqual((f.entries, f.model_calls), (settled, 1))

    def test_matching_marker_and_summary_cannot_validate_changed_review_body(self):
        self.prepare()
        f = self.f
        review_row, = f.api["pulls/7/reviews" + f.page]
        summary, = f.api["issues/7/comments" + f.page]
        for before, after in (("<pre>Mock</pre>", "<pre>Forged</pre>"),
                              ('"requested_model": "fixture"', '"requested_model": "different"')):
            with self.subTest(before=before):
                changed = review_row["body"].replace(before, after)
                self.assertNotEqual(review_row["body"], changed)
                with patch.dict(review_row, body=changed), \
                     patch.dict(summary, body="<!-- caravan-review:summary -->\n" + changed), \
                     self.assertRaisesRegex(ValueError, "private receipt"):
                    self.verify()
        with patch.dict(review_row, user={"node_id": "someone-else"}), self.assertRaises(ValueError):
            self.verify()
        with patch.dict(review_row, commit_id="c" * 40), self.assertRaises(ValueError):
            self.verify()
        f.api["issues/7/comments" + f.page].append({**summary, "id": 3})
        f.pr["comments"] = 2
        with self.assertRaisesRegex(ValueError, "summary"):
            self.verify()

    def test_verified_inline_finding_requires_action_and_wrong_inline_blocks(self):
        f = self.f
        finding = {"path": f.path, "severity": "P1", "line": 1, "side": "RIGHT", "title": "Authorization",
                   "impact": "Change accepted", "scenario": "A guest requests a change",
                   "expected_behavior": "Reject request"}
        self.prepare(findings=[finding])
        report = self.verify()
        self.assertEqual(report, {"state": "action_required", "reason": "external_review_findings",
                                  "review_id": 1, "pull_request": 7,
                                  "findings": [{k: finding[k] for k in ("severity", "path", "line", "side")}]})
        comment, = f.api["pulls/7/comments" + f.page]
        for changes in ({"line": 2}, {"side": "LEFT"}, {"body": "Altered"}, {"pull_request_review_id": 2},
                        {"start_line": 1}, {"user": {"node_id": "another-bot"}},
                        {"original_commit_id": "e" * 40}):
            with self.subTest(changes=changes), patch.dict(comment, changes), self.assertRaises(ValueError):
                self.verify()

    def test_current_validation_and_revision_are_required_at_end(self):
        self.prepare()
        f = self.f
        with patch.dict(self.jobs[0], conclusion="failure"), self.assertRaisesRegex(ValueError, "automation-tests"):
            self.verify()
        for changed in ("pulls/7", "git/ref/heads/main", "pulls/7/reviews" + f.page):
            with self.subTest(changed=changed):
                calls = []

                def read(path):
                    calls.append(path)
                    row = f.api[path]
                    final_read = 4 if "reviews" in changed else 3
                    if path == changed and calls.count(changed) == final_read:
                        if path == "pulls/7":
                            return {**row, "head": {**row["head"], "sha": "e" * 40}}
                        if path == "git/ref/heads/main":
                            return {"object": {"sha": "e" * 40}}
                        return [{**c, "body": c["body"].replace("Mock", "Edited")} for c in row]
                    return row

                with self.assertRaises(ValueError):
                    self.verify(read)


if __name__ == "__main__":
    unittest.main()
