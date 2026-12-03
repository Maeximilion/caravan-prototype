import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest

from automation.run_zone_probe import verify_commands


SERVER_ROWS = """\
command=move input=3 result=NotAdjacent before=0,1 after=0,1
command=practice input=PracticePost result=TargetOutOfReach before=0,1 after=0,1
command=move input=1 result=Moved before=0,1 after=1,1
command=practice input=DecorativePost result=IneligibleTarget before=1,1 after=1,1
command=practice input=PracticePost result=SupplyUsed before=1,1 after=1,0
command=practice input=PracticePost result=NoSupplies before=1,0 after=1,0
command=move input=-1 result=OutsidePath before=1,0 after=1,0
command=practice input=EmptyStand result=UnknownTarget before=1,0 after=1,0
"""
CLIENT_ROWS = """\
result=NotAdjacent state=0,1
result=TargetOutOfReach state=0,1
result=Moved state=1,1
result=IneligibleTarget state=1,1
result=SupplyUsed state=1,0
result=NoSupplies state=1,0
result=OutsidePath state=1,0
result=UnknownTarget state=1,0
"""


class ZoneCommandEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.logs = {name: directory / f"{name}.log" for name in ("Server", "ClientA", "ClientB")}
        self.processes = {"ClientA": SimpleNamespace(pid=101), "ClientB": SimpleNamespace(pid=202)}

        server_records = []
        for name, process in self.processes.items():
            server_records.extend(
                f"LogZoneProbe: Display: ROJ_COMMAND name={name} {row}\n"
                for row in SERVER_ROWS.splitlines()
            )
            self.logs[name].write_text("".join(
                f"LogZoneProbe: Display: ROJ_COMMAND_RECEIPT pid={process.pid} name={name} {row}\n"
                for row in CLIENT_ROWS.splitlines()
            ), encoding="utf-8")
        self.logs["Server"].write_text("".join(server_records), encoding="utf-8")

    def test_requires_full_evidence_from_both_clients(self):
        evidence = verify_commands(self.logs, self.processes)
        self.assertEqual(set(evidence), {"ClientA", "ClientB"})
        self.assertEqual(evidence["ClientB"][4]["after"], "1,0")

        lines = self.logs["ClientB"].read_text(encoding="utf-8").splitlines(keepends=True)
        self.logs["ClientB"].write_text("".join(lines[:-1]), encoding="utf-8")
        self.assertIsNone(verify_commands(self.logs, self.processes))

    def test_rejects_state_mutation_after_denial(self):
        log = self.logs["Server"]
        log.write_text(log.read_text(encoding="utf-8").replace(
            "result=NotAdjacent before=0,1 after=0,1",
            "result=NotAdjacent before=0,1 after=3,1", 1,
        ), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "ClientA server command evidence"):
            verify_commands(self.logs, self.processes)

    def test_rejects_receipts_from_wrong_process(self):
        log = self.logs["ClientB"]
        log.write_text(log.read_text(encoding="utf-8").replace("pid=202", "pid=101", 1), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "ClientB client command evidence"):
            verify_commands(self.logs, self.processes)
