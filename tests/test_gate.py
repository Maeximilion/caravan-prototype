import json
import unittest
from unittest.mock import patch

from automation import gate
from automation.gate import GATES, authorize, linked_issue, validate
from automation.source_check import prohibited


class GateTests(unittest.TestCase):
    def setUp(self):
        self.policy = dict(project_state="running", active_gate="G01", completed_gates=[],
                           suspended_gate=None, resume_target=None, eligible_issues=["MMO-G01-01"],
                           bootstrap_exception={"scope": "repository"})
        self.registry = {"issues": [{"id": "MMO-G01-01", "gate": "G01", "github_issue_number": 8},
                                    {"id": "MMO-G02-01", "gate": "G02", "github_issue_number": 15}]}

    def check(self, number, paths, resume=False):
        authorize(self.policy, self.registry, issue_number=number, paths=paths, owner_resume=resume)

    def test_setup_allowed(self):
        self.check(8, ["docs/game.md"])

    def test_locked_gate(self):
        with self.assertRaises(ValueError):
            self.check(15, ["docs/game.md"])

    def test_game_source_during_setup(self):
        for path in ["Source/Hero.cpp", "docs/Hero.uasset"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.check(8, [path])

    def test_paused_resume_is_narrow(self):
        self.policy.update(project_state="paused", active_gate=None, suspended_gate="G01", eligible_issues=[])
        self.check(None, ["governance/gates.json"], True)
        with self.assertRaises(ValueError):
            self.check(None, ["governance/gates.json", "Source/game.cpp"], True)
        with self.assertRaises(ValueError):
            self.check(None, ["governance/gates.json"])
        validate({**self.policy, "project_state": "running", "active_gate": "G01",
                  "suspended_gate": None, "eligible_issues": ["MMO-G01-01"]})
        with self.assertRaises(ValueError):
            validate({**self.policy, "suspended_gate": "G02"})

    def test_terminal(self):
        self.policy.update(project_state="completed", active_gate=None, eligible_issues=[])
        with self.assertRaises(ValueError):
            self.check(None, ["governance/gates.json"], True)

    def test_invalid_states(self):
        for update in ({"active_gate": None}, {"active_gate": "G05"}, {"completed_gates": ["G03"]},
                       {"project_state": "paused"}, {"eligible_issues": ["MMO-G02-01"]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate({**self.policy, **update})

    def test_issue_reference(self):
        self.assertEqual(linked_issue("A fix\nCloses #8"), 8)
        for text in ("", "Closes #8\nCloses #9", "Closes #0"):
            with self.assertRaises(ValueError):
                linked_issue(text)

    def test_exactly_one_gate_and_no_work_when_paused(self):
        for update in ({"active_gate": ["G00", "G01"]}, {"active_gates": ["G00", "G01"]},
                       {"project_state": "paused", "active_gate": None, "suspended_gate": "G01",
                        "eligible_issues": ["MMO-None-01"]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate({**self.policy, **update})
        with self.assertRaisesRegex(ValueError, "active_gate"):
            gate.parse_json('{"active_gate":"G00","active_gate":"G01"}')

    def test_registry_unique_issue_and_gate(self):
        issue = self.registry["issues"][0]
        for extra in (dict(issue, github_issue_number=90), dict(issue, id="MMO-G01-03"),
                      dict(issue, id="MMO-G01-02", gate="G02", github_issue_number=90),
                      dict(issue, id="MMO-G01-02", github_issue_number=90,
                           github_labels=["gate: G01", "gate: G02"])):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                authorize(self.policy, {"issues": [issue, extra]}, issue_number=8, paths=["README.md"])

    def test_lifecycle_through_pull_request_guard(self):
        def running(index):
            return dict(project_state="running", active_gate=GATES[index], completed_gates=list(GATES[:index]),
                        eligible_issues=[f"MMO-{GATES[index]}-01"], suspended_gate=None, resume_target=None)

        def inactive(policy, state, *, suspended=None, target=None, accepted=False):
            history = policy["completed_gates"] + ([policy["active_gate"]] if accepted else [])
            return dict(project_state=state, active_gate=None, completed_gates=history, eligible_issues=[],
                        suspended_gate=suspended, resume_target=target)

        def check(before, after, *, paths=("governance/gates.json", "governance/decision.json"),
                  approved=True, decision=None):
            target = before["suspended_gate"] or before["resume_target"]
            repo = {"owner": {"login": "owner"}, "full_name": "owner/project"}
            pr = {"user": {"login": "owner"}, "body": "Closes #1", "number": 7,
                  "base": {"sha": "base", "repo": repo}, "head": {"sha": "head", "repo": repo}}
            rows = [{"github_issue_number": i + 1, "id": f"MMO-{g}-01", "gate": g}
                    for i, g in enumerate(GATES)]
            rows.append({"github_issue_number": 99, "id": "MMO-G08-02", "gate": "G08"})
            current = before["active_gate"]
            if current:
                pr["body"] = f"Closes #{GATES.index(current) + 1}"
            intent = "paused" if after["suspended_gate"] else "accepted"
            evidence = {"owner": "owner", "date": "2026-12-02", "decision": intent,
                        "gate": current, "record": "https://github.com/owner/project/issues/1"}
            files = {"base:governance/gates.json": before, "head:governance/gates.json": after,
                     "base:governance/issues.json": {"issues": rows}, "head:governance/issues.json": {"issues": rows},
                     "head:governance/decision.json": evidence if decision is None else decision}
            def git(args):
                if args[1] == "show":
                    return json.dumps(files[args[-1]]).encode()
                return ("\0".join(paths) + "\0").encode()
            comments = [{"user": {"login": "owner"}, "body": f"Activate {target} base head"}] if approved else []
            with patch.object(gate.subprocess, "check_output", side_effect=git), \
                    patch.object(gate, "owner_comments", return_value=comments):
                return gate.check_pull_request({"pull_request": pr})

        g04, g08 = running(4), running(8)
        paused = inactive(g04, "paused", suspended="G04")
        accepted = inactive(g08, "paused", target="G09", accepted=True)
        check(g04, paused)
        check(paused, g04)
        check(g08, accepted)
        check(accepted, running(9))
        check(g08, inactive(g08, "completed", accepted=True))
        check(running(11), inactive(running(11), "completed", accepted=True))
        for before, after in ((paused, running(5)), (g04, inactive(g04, "paused", target="G04")),
                              (g04, inactive(g04, "completed")), (g08, running(9)),
                              (g08, inactive(g08, "paused", suspended="G09", accepted=True)),
                              (inactive(g08, "completed", accepted=True), running(9))):
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                check(before, after)
        for kwargs in ({"approved": False}, {"paths": ("governance/gates.json", "Source/game.cpp")}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                check(accepted, running(9), **kwargs)
        with self.assertRaises(ValueError):
            check(g08, accepted, decision={})
        package_decision = {"owner": "owner", "date": "2026-12-02", "decision": "package_authorized",
                            "gate": "G08", "record": "https://github.com/owner/project/issues/9"}
        check(g08, dict(g08, eligible_issues=["MMO-G08-02"]), decision=package_decision)
        with self.assertRaisesRegex(ValueError, "at least one"):
            check(g08, dict(g08, eligible_issues=[]), decision=package_decision)
        with self.assertRaisesRegex(ValueError, "at least one"):
            check(accepted, dict(running(9), eligible_issues=[]))
        with self.assertRaises(ValueError):
            check(g08, accepted, decision=package_decision)
        bootstrap = dict(self.policy, eligible_issues=["MMO-G01-01"])
        check(bootstrap, running(1), decision={"gate": "G00", "owner": "owner", "decision": "accepted",
                                               "date": "2026-12-02", "record": "https://github.com/owner/project/issues/7"})
        with self.assertRaises(ValueError):
            check(running(0), dict(running(0), bootstrap_exception={"scope": "repository"},
                                   active_gate="G01", eligible_issues=["MMO-G01-01"]))

    def test_secret_filter(self):
        self.assertFalse(prohibited(".env.example", b"PLACEHOLDER="))
        self.assertTrue(prohibited(".env", b""))
        self.assertTrue(prohibited("docs/data.txt", b"ghp_" + b"x" * 36))
