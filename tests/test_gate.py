import unittest

from automation.gate import authorize, linked_issue, validate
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
        validate({**self.policy, "project_state": "running", "active_gate": "G01", "suspended_gate": None})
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
        self.assertEqual(linked_issue("Closes #8\r\n"), 8)
        for text in ("", "Closes #8\nCloses #9", "Closes #0"):
            with self.assertRaises(ValueError):
                linked_issue(text)

    def test_secret_filter(self):
        self.assertFalse(prohibited(".env.example", b"PLACEHOLDER="))
        self.assertTrue(prohibited(".env", b""))
        self.assertTrue(prohibited("docs/data.txt", b"ghp_" + b"x" * 36))
