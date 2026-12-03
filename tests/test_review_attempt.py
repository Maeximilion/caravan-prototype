import base64
import copy
from datetime import datetime, timezone
import hashlib
import json
import unittest

from automation import review
from automation.gate import GATES, authorize, linked_issue
from automation.review_adapters import PrivateLedger
from automation.review_attempt import reserve_attempt, resolve_ledger_host, run_attempt, snapshot
from automation.review_budget import maximum_cost
from automation.review_collect import anchors
from automation.review_transport import github_transport, messages_transport


class Fixture:
    def __init__(self):
        self.repo = {"full_name": review.REPOSITORY}
        self.base, self.head, self.path = "a" * 40, "b" * 40, "docs/game.md"
        self.pr = {"number": 7, "state": "open", "draft": False, "title": "Sample",
                   "user": {"login": review.OWNER, "type": "User", "node_id": "author"},
                   "base": {"sha": self.base, "repo": self.repo, "ref": "main"},
                   "head": {"sha": self.head, "repo": self.repo}, "body": "Closes #1",
                   "changed_files": 1, "commits": 1, "comments": 0, "review_comments": 0}
        self.api = {"pulls/7": self.pr,
                    f"compare/{self.base}...{self.head}?per_page=1": {"merge_base_commit": {"sha": self.base}}}
        for commit, tree_id, data in ((self.base, "c" * 40, b"old\n"), (self.head, "d" * 40, b"new\n")):
            oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
            entry = {"path": self.path, "type": "blob", "mode": "100644", "sha": oid, "size": len(data)}
            self.api[f"git/commits/{commit}"] = {"sha": commit, "tree": {"sha": tree_id}}
            self.api[f"git/trees/{tree_id}?recursive=1"] = {"sha": tree_id, "truncated": False, "tree": [entry]}
            self.api[f"git/blobs/{oid}"] = {"sha": oid, "size": len(data), "encoding": "base64",
                                            "content": base64.b64encode(data).decode()}
        self.page = "?per_page=100&page=1"
        self.api["pulls/7/files" + self.page] = [
            {"filename": self.path, "status": "modified", "patch": "@@ -1 +1 @@\n-old\n+new"}]
        self.api["pulls/7/commits" + self.page] = [{"sha": self.head, "commit": {"message": "Fixture"}}]
        for path in ("pulls/7/reviews", "pulls/7/comments", "issues/7/comments"):
            self.api[path + self.page] = []
        self.host = "example/private-budget"
        self.oid = "1" * 40
        self.private = True
        self.entries, self.receipts = {}, {}
        self.posts, self.model_calls = [], 0
        self.conflict = False
        self.timeout = False
        self.config = dict(review.read_policy("review-policy.json"), mode="approved-inference", include_changed_text=False,
                           approved_model="fixture", ledger_host=self.host, pool="one",
                           approved_price_version="fixture-rate", input_token_bound=200,
                           verified_model_context_tokens=200,
                           output_token_limit=100, input_price_per_million_microusd=2_000_000,
                           output_price_per_million_microusd=10_000_000, max_bytes=20000,
                           approved_paths=[self.path], publisher_id="independent",
                           bounded_account_evidence="fixture", isolation_evidence="fixture",
                           absolute_input_bound_evidence="fixture")

        self.config.pop("anthropic_workspace_digest", None)

    def ledger_api(self, method, path, body):
        root = f"repos/{self.host}"
        if path == root:
            return {"full_name": self.host, "private": self.private}
        if path == root + "/git/ref/heads/automation-state":
            return {"ref": "refs/heads/automation-state", "node_id": "ledger-branch",
                    "object": {"type": "commit", "sha": self.oid}}
        if path == root + "/contents/review-budget.json?ref=" + self.oid:
            data = json.dumps({"schema_version": 1, "pool": "one", "entries": self.entries}).encode()
            return {"type": "file", "size": len(data), "encoding": "base64",
                    "content": base64.b64encode(data).decode()}
        assert path == "graphql" and method == "POST"
        commit = body["variables"]["input"]
        assert commit["branch"] == {"id": "ledger-branch"}
        if self.conflict or commit["expectedHeadOid"] != self.oid:
            return {"errors": [{"message": "stale head"}]}
        self.oid = hashlib.sha1(self.oid.encode()).hexdigest()
        self.entries = json.loads(base64.b64decode(commit["fileChanges"]["additions"][0]["contents"]))["entries"]
        return {"data": {"createCommitOnBranch": {"commit": {"oid": self.oid}}}}

    def publisher(self, method, path, body):
        path = path.removeprefix(f"repos/{review.REPOSITORY}/")
        if method == "GET":
            return self.api[path]
        self.posts.append((method, path, body))
        if method == "PATCH":
            assert path == "issues/comments/2"
            row, = self.api["issues/7/comments" + self.page]
            row["body"] = body["body"]
            return row
        assert method == "POST"
        if path == "pulls/7/reviews":
            assert body["event"] == "COMMENT"
            row = {"id": 1, "user": {"node_id": "independent"}, "commit_id": body["commit_id"],
                   "state": "COMMENTED", "body": body["body"]}
        else:
            assert path == "issues/7/comments"
            row = {"id": 2, "user": {"node_id": "independent"}, "body": body["body"]}
            self.pr["comments"] += 1
        self.api[path + self.page].append(row)
        return row

    def model(self, path, headers, body):
        self.model_calls += 1
        assert list(self.entries.values())[0]["actual"] is None
        assert path == "/v1/messages" and "tools" not in body
        assert (body["service_tier"], body["speed"], body["inference_geo"]) == ("standard_only", "standard", "global")
        format_spec = body["output_config"]["format"]
        assert format_spec["type"] == "json_schema" and format_spec["schema"]["additionalProperties"] is False
        if self.timeout:
            raise TimeoutError("fixture")
        output = {"schema_version": 1, "complete": True, "summary": "Mock", "coverage": [self.path],
                  "findings": [], "limitations": []}
        return {"id": "mock-id", "type": "message", "role": "assistant", "stop_reason": "end_turn",
                "model": body["model"], "content": [{"type": "text", "text": json.dumps(output)}],
                "usage": {"input_tokens": 40, "output_tokens": 10}}

    def save(self, key, record):
        assert key not in self.receipts
        self.receipts[key] = record

    def load(self, key):
        return self.receipts.get(key)

    def run(self, *, change_response=None):
        def verify():
            return self.pr, review.digest(self.config)

        def infer(*args):
            response = self.model(*args)
            if change_response is not None:
                change_response(response)
            return response

        return run_attempt(self.config, subject=verify, read=self.api.__getitem__,
                           private_ledger=PrivateLedger(self.ledger_api, host=self.host, pool="one"),
                           inference=infer, publisher=self.publisher, receipts=self,
                           clock=lambda: datetime(2026, 12, 1, tzinfo=timezone.utc))


class ScopedReferenceTests(unittest.TestCase):
    reference = ".github/workflows/review-smoke.yml"

    def test_runbook_includes_its_verifier_and_budget_contracts(self):
        paths = review.read_policy("review-policy.json")["reference_paths_by_change"]["docs/review.md"]
        self.assertIn("automation/review_verify.py", paths)
        self.assertIn("automation/review_budget.py", paths)

    def setUp(self):
        self.f = Fixture()
        self.base_tree = self.f.api[f"git/trees/{'c' * 40}?recursive=1"]["tree"]
        self.head_tree = self.f.api[f"git/trees/{'d' * 40}?recursive=1"]["tree"]
        self.mapping = {self.f.path: [self.reference]}
        self.f.config["reference_paths_by_change"] = self.mapping

    def add_text(self, tree, path, body, mode="100644"):
        oid = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
        tree.append({"path": path, "type": "blob", "mode": mode, "sha": oid, "size": len(body)})
        self.f.api[f"git/blobs/{oid}"] = {"sha": oid, "size": len(body), "encoding": "base64",
                                         "content": base64.b64encode(body).decode()}

    def packet(self):
        f = self.f
        return snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)

    def test_exact_rule_expands_context_and_counts_full_manifest_bytes(self):
        f = self.f
        for tree in (self.base_tree, self.head_tree):
            self.add_text(tree, self.reference, "name: Prüflauf\n".encode())
        self.mapping[self.reference] = ["not-selected.md"]
        packet = self.packet()
        manifest = packet["manifest"]
        self.assertEqual(manifest["text"][self.reference], dict(base="name: Prüflauf\n", head="name: Prüflauf\n"))
        self.assertEqual(set(manifest["text"]), {f.path, self.reference})
        self.assertEqual(set(manifest["diff"]), {f.path})
        self.assertEqual(set(packet["lines"]), {f.path})
        self.assertEqual(set(manifest["changed_lines"]), {f.path})
        size = len(json.dumps(manifest, ensure_ascii=False).encode())
        f.config["max_bytes"] = size - 1
        with self.assertRaisesRegex(ValueError, "entire manifest"):
            self.packet()
        f.config["max_bytes"] = size
        self.assertEqual(self.packet()["manifest"], manifest)
        f.config.pop("reference_paths_by_change")
        previous = self.packet()
        self.assertEqual(set(previous["manifest"]["text"]), {f.path})
        self.assertNotEqual(previous["identifier"], packet["identifier"])

    def test_unrelated_change_and_pr_supplied_references_keep_original_scope(self):
        f = self.f
        self.mapping.clear()
        self.mapping["other/docs/game.md"] = [self.reference]
        f.pr.update(reference_paths_by_change={f.path: [self.reference]}, body=f"Read {self.reference}")
        packet = self.packet()
        f.config.pop("reference_paths_by_change")
        self.assertEqual(packet["manifest"], self.packet()["manifest"])
        self.assertEqual(set(packet["manifest"]["text"]), {f.path})

    def test_deletion_and_both_rename_paths_can_trigger_reference_loading(self):
        f = self.f
        destination = "docs/renamed.md"
        self.add_text(self.base_tree, self.reference, b"name: Review\n")
        for status, trigger, target, patch in (
            ("removed", f.path, f.path, "@@ -1 +0,0 @@\n-old"),
            ("renamed", f.path, destination, "@@ -1 +1 @@\n-old\n+new"),
            ("renamed", destination, destination, "@@ -1 +1 @@\n-old\n+new"),
        ):
            with self.subTest(status=status, trigger=trigger):
                self.head_tree.clear()
                self.add_text(self.head_tree, self.reference, b"name: Review\n")
                item = {"filename": target, "status": status, "patch": patch}
                if status == "renamed":
                    self.add_text(self.head_tree, target, b"new\n")
                    item["previous_filename"] = f.path
                f.api["pulls/7/files" + f.page] = [item]
                f.config["include_changed_text"] = True
                f.config["reference_paths_by_change"] = {trigger: [self.reference]}
                packet = self.packet()
                self.assertEqual(packet["manifest"]["text"][self.reference],
                                 {"base": "name: Review\n", "head": "name: Review\n"})
                self.assertEqual(set(packet["lines"]), {target})
                self.assertEqual(packet["lines"][target],
                                 {"LEFT": [1], "RIGHT": [1] if status == "renamed" else []})

    def test_reference_rule_cannot_authorize_an_unapproved_changed_path(self):
        f = self.f
        self.add_text(self.base_tree, self.reference, b"name: Old review\n")
        self.add_text(self.head_tree, self.reference, b"name: New review\n")
        f.pr["changed_files"] = 2
        f.api["pulls/7/files" + f.page].append({
            "filename": self.reference, "status": "modified",
            "patch": "@@ -1 +1 @@\n-name: Old review\n+name: New review"})
        with self.assertRaisesRegex(ValueError, "trusted path scope"):
            self.packet()
        f.config["include_changed_text"] = True
        packet = self.packet()
        self.assertEqual(packet["manifest"]["text"][self.reference],
                         {"base": "name: Old review\n", "head": "name: New review\n"})
        self.assertEqual(packet["lines"][self.reference], {"LEFT": [1], "RIGHT": [1]})

    def test_removed_or_renamed_reference_is_read_at_its_original_path(self):
        f = self.f
        self.add_text(self.base_tree, self.reference, b"name: Review\n")
        files = f.api["pulls/7/files" + f.page]
        files.append({"filename": self.reference, "status": "removed", "patch": "@@ -1 +0,0 @@\n-name: Review"})
        f.pr["changed_files"] = 2
        f.config["include_changed_text"] = True
        removed = self.packet()
        self.assertEqual(removed["manifest"]["text"][self.reference], {"base": "name: Review\n"})
        self.assertEqual(removed["lines"][self.reference], {"LEFT": [1], "RIGHT": []})
        new_path = ".github/workflows/review-renamed.yml"
        self.add_text(self.head_tree, new_path, b"name: Review\n")
        files[-1] = {"filename": new_path, "previous_filename": self.reference, "status": "renamed"}
        renamed = self.packet()
        self.assertEqual(renamed["manifest"]["text"][self.reference], {"base": "name: Review\n"})
        self.assertEqual(renamed["manifest"]["text"][new_path], {"head": "name: Review\n"})
        self.assertEqual(set(renamed["lines"]), {f.path, new_path})
        self.assertEqual(renamed["lines"][new_path], {"LEFT": [], "RIGHT": []})

    def test_rejects_malformed_missing_or_ineligible_reference(self):
        for reference in ("https://example.test/guide.md", "C:/outside.md", "../guide.md", "/guide.md",
                          "private/guide.md", ".github\\workflows\\review-smoke.yml", ".env"):
            with self.subTest(reference=reference), self.assertRaisesRegex(ValueError, "reference path policy"):
                self.mapping[self.f.path] = [reference]
                self.packet()
        self.mapping[self.f.path] = self.reference
        with self.assertRaisesRegex(ValueError, "reference path policy"):
            self.packet()
        self.mapping[self.f.path] = [self.reference]
        with self.assertRaisesRegex(ValueError, "unknown or excluded context path"):
            self.packet()
        for tree in (self.base_tree, self.head_tree):
            self.add_text(tree, self.reference, b"linked.yml", mode="120000")
        with self.assertRaisesRegex(ValueError, "ineligible file or link"):
            self.packet()


class ReviewAttemptTests(unittest.TestCase):
    def test_private_host_digest_and_changed_text_with_trusted_context(self):
        f = Fixture()
        binding = "sha256:" + review.digest(f.host)
        self.assertEqual(resolve_ledger_host(binding, f.host), f.host)
        for supplied in (None, "other/budget"):
            with self.assertRaisesRegex(ValueError, "binding"):
                resolve_ledger_host(binding, supplied)
        # A fixed, unchanged context file is present on both revisions.
        original = f.api[f"git/trees/{'c' * 40}?recursive=1"]["tree"][0]
        for tree_id in ("c" * 40, "d" * 40):
            f.api[f"git/trees/{tree_id}?recursive=1"]["tree"].append(dict(original, path="README.md"))
        f.config.update(include_changed_text=True, approved_paths=["README.md"], ledger_host=binding)
        packet = snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        self.assertEqual(set(packet["manifest"]["text"]), {"README.md", f.path})
        self.assertEqual(packet["manifest"]["changed_lines"], {f.path: {"LEFT": [[1, 1]], "RIGHT": [[1, 1]]}})
        self.assertEqual(set(packet["lines"]), {f.path})
        f.api[f"git/trees/{'d' * 40}?recursive=1"]["tree"][0]["mode"] = "120000"
        with self.assertRaisesRegex(ValueError, "ineligible"):
            snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)

    def test_request_ranges_match_verified_rename_lines_and_count_toward_limit(self):
        f = Fixture()
        destination = "docs/renamed.md"
        for tree_id, path, body in (
            ("c" * 40, f.path, b"before\nold a\nold b\ngap\nold c\n"),
            ("d" * 40, destination, b"before\nnew\ngap\nnew a\nnew b\n"),
        ):
            oid = hashlib.sha1(f"blob {len(body)}\0".encode() + body).hexdigest()
            f.api[f"git/trees/{tree_id}?recursive=1"]["tree"][0].update(path=path, sha=oid, size=len(body))
            f.api[f"git/blobs/{oid}"] = {"sha": oid, "size": len(body), "encoding": "base64",
                                        "content": base64.b64encode(body).decode()}
        f.api["pulls/7/files" + f.page] = [{
            "filename": destination, "previous_filename": f.path, "status": "renamed",
            "patch": "@@ -2,4 +2,4 @@\n-old a\n-old b\n+new\n gap\n-old c\n+new a\n+new b",
        }]
        f.config["include_changed_text"] = True
        get_packet = lambda: snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        packet = get_packet()
        request = json.dumps(packet["manifest"], ensure_ascii=False)
        f.config["max_bytes"] = len(request.encode("utf-8")) - 1
        with self.assertRaisesRegex(ValueError, "entire manifest"):
            f.run()
        self.assertEqual((f.entries, f.model_calls), ({}, 0))
        f.config["max_bytes"] += 1
        packet = get_packet()
        expected = {destination: {"LEFT": [[2, 3], [5, 5]], "RIGHT": [[2, 2], [4, 5]]}}
        original_model = f.model

        def verify_request(path, headers, body):
            sent = body["messages"][0]["content"]
            self.assertEqual(sent, request)
            self.assertEqual(json.loads(sent)["changed_lines"], expected)
            response = original_model(path, headers, body)
            finding = {"path": destination, "side": "LEFT", "line": 5, "severity": "P1",
                       "title": "Synthetic finding", "scenario": "Example scenario",
                       "impact": "Example impact", "expected_behavior": "Example fix"}
            output = json.loads(response["content"][0]["text"])
            response["content"][0]["text"] = json.dumps({**output, "coverage": [destination], "findings": [finding]})
            return response

        f.model = verify_request
        self.assertEqual(f.run(), packet["identifier"])
        review_body = f.posts[0][2]
        self.assertIn(f'"manifest": "{review.digest(json.loads(request))}"', review_body["body"])
        posted = review_body["comments"][0]
        self.assertEqual((posted["path"], posted["side"], posted["line"]), (destination, "LEFT", 5))

    def test_isolated_transports_dispatch_only_expected_actions(self):
        sent = []
        def fake_send(host, method, path, headers, body):
            sent.append((host, method, path))
            return {}
        reader = github_transport("fixture", role="reader", repository=review.REPOSITORY, send=fake_send)
        publisher = github_transport("fixture", role="publisher", repository=review.REPOSITORY, send=fake_send)
        root = f"repos/{review.REPOSITORY}"
        reader("GET", root + "/pulls/7", None)
        with self.assertRaises(ValueError):
            reader("POST", root + "/pulls/7/reviews", {})
        with self.assertRaises(ValueError):
            publisher("POST", root + "/pulls/7/reviews", {"event": "APPROVE"})
        with self.assertRaises(ValueError):
            reader("GET", "repos/example/another", None)
        messages_transport("fixture", send=fake_send)("/v1/messages", {"anthropic-version": "2026-10-21"},
                                                       {"stream": False})
        self.assertEqual(sent, [("api.github.com", "GET", "/" + root + "/pulls/7"),
                                ("api.anthropic.com", "POST", "/v1/messages")])

    def test_private_receipt_persistence_is_idempotent(self):
        f = Fixture()
        key = f.run()
        ledger = PrivateLedger(f.ledger_api, host=f.host, pool="one")
        ledger.save(key, f.receipts[key])
        self.assertEqual(ledger.load(key), f.receipts[key])
        oid = f.oid
        ledger.save(key, f.receipts[key])
        self.assertEqual(f.oid, oid)
        with self.assertRaisesRegex(ValueError, "differs"):
            ledger.save(key, dict(f.receipts[key], at="other"))
    def test_paid_adapter_path_with_test_transports_only(self):
        f = Fixture()
        key = f.run()
        self.assertEqual((f.model_calls, len(f.posts), f.entries[key]["actual"]), (1, 2, 180))
        self.assertEqual(f.run(), key)
        self.assertEqual((f.model_calls, len(f.posts)), (1, 2))
        self.assertTrue(f.receipts[key]["usage"]["response_id"] == "mock-id")

    def test_messages_thinking_prefix_is_excluded_from_receipt_and_publication(self):
        omitted = {"type": "thinking", "thinking": "", "signature": "fixture-signature"}
        summarized = dict(omitted, thinking="fixture-thinking-summary")
        redacted = {"type": "redacted_thinking", "data": "fixture-redacted-data"}
        for prefix in ([omitted], [redacted], [summarized, redacted, omitted]):
            with self.subTest(types=[block["type"] for block in prefix]):
                f = Fixture()

                def add_prefix(response):
                    response["content"][:0] = prefix

                key = f.run(change_response=add_prefix)
                self.assertEqual(f.model_calls, 1)
                self.assertEqual(f.receipts[key]["output"]["summary"], "Mock")
                self.assertEqual(f.receipts[key]["usage"]["output_tokens"], 10)
                self.assertEqual(f.entries[key]["actual"], 180)
                self.assertEqual(len(f.posts), 2)
                persisted = json.dumps([f.receipts, f.entries, f.posts])
                for value in ("fixture-signature", "fixture-thinking-summary", "fixture-redacted-data"):
                    self.assertNotIn(value, persisted)

    def test_messages_invalid_content_or_billing_keeps_reservation(self):
        thinking = {"type": "thinking", "thinking": "", "signature": "fixture-signature"}
        redacted = {"type": "redacted_thinking", "data": "fixture-redacted-data"}
        for case in ("no text", "second text", "thinking after text", "tool block", "unknown block",
                     "non-object block", "malformed thinking", "malformed redaction",
                     "wrong model", "unknown stop", "truncated with cache", "output limit"):
            with self.subTest(case=case):
                f = Fixture()

                def change(response):
                    text = response["content"][0]
                    if case == "wrong model":
                        response["model"] = "other-fixture"
                    elif case == "unknown stop":
                        response["stop_reason"] = "unknown"
                    elif case == "truncated with cache":
                        response["stop_reason"] = "max_tokens"
                        response["usage"]["cache_read_input_tokens"] = 4
                    elif case == "output limit":
                        response["usage"]["output_tokens"] = f.config["output_token_limit"] + 1
                    options = {
                        "no text": [thinking, redacted],
                        "second text": [thinking, text, text],
                        "thinking after text": [text, thinking],
                        "tool block": [thinking, {"type": "tool_use"}, text],
                        "unknown block": [{"type": "unknown"}, text],
                        "non-object block": [None, text],
                        "malformed thinking": [dict(thinking, signature=None), text],
                        "malformed redaction": [dict(redacted, data=42), text],
                    }
                    response["content"] = options.get(case, [thinking, text])

                with self.assertRaises(ValueError):
                    f.run(change_response=change)
                self.assertEqual(f.model_calls, 1)
                self.assertIsNone(next(iter(f.entries.values()))["actual"])
                self.assertFalse(f.receipts)
                self.assertFalse(f.posts)

    def test_only_fixed_blocker_codes_survive_rejection_and_settlement(self):
        from automation.review_adapters import result_schema
        from automation.review_attempt import require_publishable
        f = Fixture()
        codes = result_schema()["properties"]["limitations"]["items"]["enum"]
        self.assertIn("live_evidence", codes)
        def limited(response):
            block = response["content"][0]
            output = json.loads(block["text"])
            output.update(complete=False, limitations=["live_evidence", "untrusted diagnostic", "live_evidence"])
            block["text"] = json.dumps(output)
        with self.assertRaisesRegex(ValueError, "invalid_review/limitations/live_evidence"):
            f.run(change_response=limited)
        key, entry = next(iter(f.entries.items()))
        receipt = f.receipts[key]
        self.assertEqual(receipt["limitation_codes"], ["live_evidence"])
        self.assertNotIn("untrusted diagnostic", json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, "invalid limitation codes"):
            require_publishable({**receipt, "limitation_codes": ["untrusted diagnostic"]})
        with self.assertRaisesRegex(ValueError, "invalid_review/limitations/live_evidence"):
            f.run()
        self.assertEqual((entry["actual"], f.model_calls, f.posts), (180, 1, []))

    def test_billed_invalid_reviews_are_discarded_and_never_retried(self):
        finding = {"path": "docs/game.md", "side": "RIGHT", "line": 1, "severity": "P1",
                   "title": "Synthetic finding", "scenario": "Example scenario",
                   "impact": "Example impact", "expected_behavior": "Example fix"}
        cases = {
            "invalid_json": {},
            "protected_text": {"summary": "sk-ant-" + "Z" * 25},
            "invalid_schema": {"private_reasoning": "discard this"},
            "incomplete": {"complete": False},
            "limitations": {"complete": False, "limitations": ["private fixture limitation"]},
            "path_coverage": {"coverage": []},
            "invalid_anchor": {"findings": [{**finding, "line": 2}]},
            "invalid_findings": {"findings": [{**finding, "severity": "P2"}] * 4},
            "refusal": {},
        }
        for case, changes in cases.items():
            with self.subTest(case=case):
                f = Fixture()

                def change(response):
                    if case == "refusal":
                        response["stop_reason"] = "refusal"
                    text = response["content"][0]
                    output = json.loads(text["text"])
                    output["summary"] = "private-invalid-review-content"
                    output.update(changes)
                    text["text"] = "{private-invalid-review-content" if case == "invalid_json" else json.dumps(output)
                    if case == "protected_text":
                        text["text"] = text["text"].replace("sk-ant-", r"\u0073k-ant-")
                    response["content"].insert(0, {"type": "thinking", "thinking": "private-fixture-reasoning",
                                                   "signature": "fixture-signature"})

                message = f"Review incomplete ({'refusal' if case == 'refusal' else 'invalid_review/' + case})."
                with self.assertRaises(ValueError) as raised:
                    f.run(change_response=change)
                self.assertEqual(str(raised.exception), message)
                key, receipt = next(iter(f.receipts.items()))
                self.assertEqual(receipt["incomplete_reason"], "refusal" if case == "refusal" else "invalid_review")
                self.assertEqual(receipt.get("invalid_review_reason"), None if case == "refusal" else case)
                self.assertNotIn("output", receipt)
                stored = json.dumps(receipt)
                for private in ("private-invalid-review-content", "private-fixture-reasoning", "fixture-signature",
                                "discard this", "private fixture limitation", "sk-ant-"):
                    self.assertNotIn(private, stored + message)
                settled_revision = f.oid
                with self.assertRaises(ValueError) as repeated:
                    f.run()
                self.assertEqual(str(repeated.exception), message)
                self.assertEqual((f.entries[key]["actual"], f.oid, f.model_calls, f.posts),
                                 (180, settled_revision, 1, []))

    def test_inactive_public_or_stale_ledger_denies_inference(self):
        for case in ("inactive", "public", "conflict"):
            f = Fixture()
            if case == "inactive":
                f.config["mode"] = "metadata-only"
            elif case == "public":
                f.private = False
            else:
                f.conflict = True
            with self.subTest(case=case), self.assertRaises(ValueError):
                f.run()
            self.assertEqual((f.model_calls, f.posts), (0, []))

    def test_overlapping_reservations_cannot_both_claim_the_last_budget(self):
        f = Fixture()
        clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        maximum = maximum_cost(f.config["input_token_bound"], f.config["output_token_limit"],
                               f.config["input_price_per_million_microusd"],
                               f.config["output_price_per_million_microusd"])
        prior = "a" * 64
        spent = f.config["max_monthly_usd"] * 1_000_000 - maximum
        f.entries[prior] = {"maximum": spent, "actual": spent, "month": "2026-12",
                            "price_version": f.config["approved_price_version"]}
        manifest = {"base": f.base, "head": f.head}
        first = {"number": 7, "identifier": "b" * 64, "manifest": manifest}
        second = {"number": 8, "identifier": "c" * 64, "manifest": manifest}
        original_head = f.oid
        expected_heads = []
        confirmed = []

        def request(method, path, body):
            if method == "POST":
                expected_heads.append(body["variables"]["input"]["expectedHeadOid"])
                # Pause the first CAS before applying it so the second reads the same head.
                if len(expected_heads) == 1:
                    confirmed.append(reserve_attempt(f.config, second, second_ledger, clock))
            return f.ledger_api(method, path, body)

        first_ledger = PrivateLedger(request, host=f.host, pool="one")
        second_ledger = PrivateLedger(request, host=f.host, pool="one")
        with self.assertRaisesRegex(ValueError, "ledger write conflicted"):
            reserve_attempt(f.config, first, first_ledger, clock)
        self.assertEqual(expected_heads, [original_head, original_head])
        winner = second["identifier"]
        self.assertEqual(confirmed, [{"fresh": True, "identifier": winner, "month": "2026-12"}])
        self.assertEqual(set(f.entries), {prior, winner})
        self.assertEqual(f.entries[winner]["maximum"], maximum)
        self.assertIsNone(f.entries[winner]["actual"])

        committed_head = f.oid
        self.assertNotEqual(committed_head, original_head)
        with self.assertRaisesRegex(ValueError, "shared monthly budget exhausted"):
            reserve_attempt(f.config, first, first_ledger, clock)
        self.assertIs(reserve_attempt(f.config, second, second_ledger, clock)["fresh"], False)
        self.assertEqual(f.oid, committed_head)
        self.assertEqual(expected_heads, [original_head, original_head])

    def test_revision_claim_cannot_race_under_a_second_fingerprint(self):
        f = Fixture()
        clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        packet = snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        changed = dict(packet, identifier="b" * 64)
        writer = PrivateLedger(f.ledger_api, host=f.host, pool="one")

        def overlap(method, path, body):
            if method == "POST":
                self.assertTrue(reserve_attempt(f.config, changed, writer, clock)["fresh"])
            return f.ledger_api(method, path, body)

        competing_writer = PrivateLedger(overlap, host=f.host, pool="one")
        with self.assertRaisesRegex(ValueError, "ledger write conflicted"):
            reserve_attempt(f.config, packet, competing_writer, clock)
        with self.assertRaisesRegex(ValueError, "revision already claimed"):
            reserve_attempt(f.config, packet, writer, clock)
        self.assertFalse(reserve_attempt(f.config, changed, writer, clock)["fresh"])
        self.assertEqual(list(f.entries), [changed["identifier"]])

    def test_legacy_unattributed_reservation_blocks_only_its_pr(self):
        f = Fixture()
        clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        packet = snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        writer = PrivateLedger(f.ledger_api, host=f.host, pool="one")
        legacy = "b" * 64
        f.entries[legacy] = {"subject": f"{review.REPOSITORY}#7", "month": "2026-12", "maximum": 200,
                             "actual": 100, "price_version": "test", "receipt": {"incomplete_reason": "max_tokens"}}
        with self.assertRaisesRegex(ValueError, "legacy reservation unresolved"):
            reserve_attempt(f.config, packet, writer, clock)
        self.assertFalse(reserve_attempt(f.config, dict(packet, identifier=legacy), writer, clock)["fresh"])
        self.assertTrue(reserve_attempt(f.config, dict(packet, number=8), writer, clock)["fresh"])
        self.assertNotIn("revision", f.entries[legacy])

    def test_settled_known_revision_allows_a_different_base_or_head(self):
        for changed in ("base", "head"):
            with self.subTest(changed=changed):
                f = Fixture()
                clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
                f.run()
                packet = {"number": 7, "identifier": "c" * 64, "manifest": {"base": f.base, "head": f.head}}
                packet["manifest"][changed] = "e" * 40
                writer = PrivateLedger(f.ledger_api, host=f.host, pool="one")
                self.assertTrue(reserve_attempt(f.config, packet, writer, clock)["fresh"])

    def test_lost_reservation_confirmation_does_not_authorize_recovery_dispatch(self):
        f = Fixture()
        clock = lambda: datetime(2026, 12, 1, tzinfo=timezone.utc)
        packet = snapshot(f.config, lambda: (f.pr, review.digest(f.config)), f.api.__getitem__)
        writes = []

        def request(method, path, body):
            response = f.ledger_api(method, path, body)
            if method == "POST":
                writes.append(response["data"]["createCommitOnBranch"]["commit"]["oid"])
                raise TimeoutError("lost commit confirmation")
            return response

        ledger = PrivateLedger(request, host=f.host, pool="one")
        with self.assertRaisesRegex(TimeoutError, "lost commit confirmation"):
            reserve_attempt(f.config, packet, ledger, clock)
        self.assertEqual(set(f.entries), {packet["identifier"]})
        self.assertIsNone(f.entries[packet["identifier"]]["actual"])

        recovered = reserve_attempt(f.config, packet, ledger, clock)
        self.assertIs(recovered["fresh"], False)
        with self.assertRaisesRegex(ValueError, "reservation is unresolved; never repeat inference"):
            f.run()
        self.assertEqual(writes, [f.oid])
        self.assertEqual((f.model_calls, f.receipts, f.posts), (0, {}, []))

    def test_timeout_keeps_reservation_and_prevents_duplicate_request(self):
        f = Fixture()
        f.timeout = True
        with self.assertRaises(TimeoutError):
            f.run()
        f.timeout = False
        with self.assertRaisesRegex(ValueError, "unresolved"):
            f.run()
        self.assertEqual(f.model_calls, 1)
        self.assertIsNone(next(iter(f.entries.values()))["actual"])
        self.assertFalse(f.posts)

    def test_changed_head_or_unexplained_blob_blocks_publication(self):
        f = Fixture()
        original_save = f.save
        def update(key, record):
            original_save(key, record)
            f.pr["head"]["sha"] = "f" * 40
        f.save = update
        with self.assertRaisesRegex(ValueError, "revision"):
            f.run()
        self.assertFalse(f.posts)
        for change in ("missing patch", "wrong hash", "truncated tree", "missing discussion", "unknown path"):
            f = Fixture()
            if change == "missing patch":
                f.api["pulls/7/files" + f.page][0].pop("patch")
            elif change == "wrong hash":
                blob = next(v for k, v in f.api.items() if k.startswith("git/blobs/"))
                blob["content"] = base64.b64encode(b"bad\n").decode()
            elif change == "truncated tree":
                f.api[f"git/trees/{'c' * 40}?recursive=1"]["truncated"] = True
            elif change == "missing discussion":
                f.pr["comments"] = 2
            else:
                f.config["approved_paths"] = ["readme.md"]
            with self.subTest(change=change), self.assertRaises(ValueError):
                f.run()
            self.assertEqual(f.model_calls, 0)

    def test_diff_evidence_for_no_newline_add_remove_and_missing_hunks(self):
        snip = "@@ -1 +1 @@\n-one\n+two\n\\ No newline at end of file"
        self.assertEqual(anchors("one\n", "two", snip), {"LEFT": [1], "RIGHT": [1]})
        self.assertEqual(anchors("", "a\n", "@@ -0,0 +1 @@\n+a")["RIGHT"], [1])
        self.assertEqual(anchors("a\n", "", "@@ -1 +0,0 @@\n-a")["LEFT"], [1])
        with self.assertRaises(ValueError):
            anchors("one\nold\n", "two\nnew\n", "@@ -1 +1 @@\n-one\n+two")

    def test_shared_gate_contract(self):
        policy = dict(project_state="running", active_gate="G01", completed_gates=["G00"],
                      eligible_issues=["MMO-G01-01"], suspended_gate=None, resume_target=None)
        registry = {"issues": [{"github_issue_number": 23, "id": "MMO-G01-01", "gate": "G01"}]}
        authorize(policy, registry, issue_number=linked_issue("Closes #23"), paths=["docs/game.md"])
        with self.assertRaises(ValueError):
            authorize(policy, registry, issue_number=linked_issue("Closes #24"), paths=["docs/game.md"])

    def test_controller_consumes_exact_owner_resume_evidence(self):
        f = Fixture()
        f.repo["owner"] = {"login": review.OWNER}
        policy = dict(project_state="paused", active_gate=None, completed_gates=list(GATES[:9]), eligible_issues=[],
                      suspended_gate=None, resume_target="G09")
        proposal = dict(policy, project_state="running", active_gate="G09",
                        resume_target=None, eligible_issues=["MMO-G09-01"])
        registry = {"issues": [{"github_issue_number": 64, "id": "MMO-G09-01", "gate": "G09"}]}
        path = "governance/gates.json"
        data = json.dumps(proposal).encode()
        oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        head_tree = f.api[f"git/trees/{'d' * 40}?recursive=1"]
        head_tree["tree"] = [{"sha": oid, "type": "blob", "mode": "100644", "path": path, "size": len(data)}]
        f.api[f"git/blobs/{oid}"] = {"encoding": "base64", "content": base64.b64encode(data).decode(),
                                     "sha": oid, "size": len(data)}
        owner = {"id": 1, "user": {"login": review.OWNER}, "body": f"Activate G09 {f.base} {f.head}"}
        f.pr["comments"] = 1
        f.api["issues/7/comments" + f.page] = [owner]
        review.verify_gate(f.pr, [path], policy, registry, f.api.__getitem__)
        with self.assertRaises(ValueError):
            review.verify_gate(f.pr, [path, "Game/main.cpp"], policy, registry, f.api.__getitem__)
        owner["body"] = f"Activate G09 {f.base} {'f' * 40}"
        with self.assertRaises(ValueError):
            review.verify_gate(f.pr, [path], policy, registry, f.api.__getitem__)
