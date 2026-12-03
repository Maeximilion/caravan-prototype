import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "automation"))

from run_connection_probe import LoopbackLink, LoopbackRelay, closed_connection, command_latency, verify_rejoin
from run_zone_probe import ZONE


class ConnectionProbeTest(unittest.TestCase):
    def test_loss_counts_each_direction_and_ignores_a_replacement_sender(self):
        relay = LoopbackRelay(None, 17817, 60, 2)
        link = LoopbackLink(None)
        client = ("127.0.0.1", 32100)
        relay.receive(link, client, b"a", 1.0)
        relay.receive(link, ("127.0.0.1", 32101), b"other", 1.01)
        relay.receive(link, relay.server, b"b", 1.02)
        relay.receive(link, client, b"c", 1.03)
        relay.receive(link, relay.server, b"d", 1.04)

        self.assertEqual(len(relay.pending), 2)
        self.assertAlmostEqual(relay.pending[0][0], 1.06)
        self.assertEqual(relay.pending[0][3:5], (relay.server, b"a"))
        self.assertAlmostEqual(relay.pending[1][0], 1.08)
        self.assertEqual(relay.pending[1][3:5], (client, b"b"))
        for direction in link.directions.values():
            self.assertEqual((direction.received, direction.dropped), (2, 1))
            direction.delays.append(60.5)
        self.assertEqual(link.summary()["up"]["pending"], 0)
        self.assertEqual(link.summary()["up"]["relay_delay"]["p95_ms"], 60.5)

    def test_command_round_trip_uses_intervals_between_consecutive_receipts(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "Client.log"
            log.write_text(
                "[2026.12.03-16.00.00:010][1]LogZoneProbe: Display: ROJ_COMMAND_RECEIPT result=Moved\n"
                "[2026.12.03-16.00.00:055][3]LogZoneProbe: Display: ROJ_CLIENT receipt=3\n"
                "[2026.12.03-16.00.00:072][4]LogZoneProbe: Display: ROJ_COMMAND_RECEIPT result=SupplyUsed\n"
                "[2026.12.03-16.00.00:130][7]LogZoneProbe: Display: ROJ_COMMAND_RECEIPT result=NoSupplies\n",
                encoding="utf-8",
            )
            self.assertEqual(command_latency(log), {"samples": 2, "min_ms": 58, "p95_ms": 62, "max_ms": 62})

    def test_normal_close_requires_reason_and_removal_of_the_original_endpoint(self):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "Server.log"
            endpoint = "127.0.0.1:32100"
            before_remove = (
                f"LogNet: UNetConnection::Close: RemoteAddr: {endpoint}, Name: IpConnection\n"
                "LogNet: - Result=ControlChannelClose, ErrorContext=\"ControlChannelClose\"\n"
            )
            remove = f"LogNet: UNetDriver::RemoveClientConnection - Removed address {endpoint} from list"
            log.write_text(before_remove, encoding="utf-8")
            self.assertIsNone(closed_connection(log, endpoint))
            log.write_text(before_remove + remove, encoding="utf-8")
            self.assertEqual(closed_connection(log, endpoint), remove)
            log.write_text(before_remove.replace("ControlChannelClose", "ConnectionTimeout") + remove,
                           encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "No normal control-channel close"):
                closed_connection(log, endpoint)

    def test_rejoin_requires_a_new_log_and_a_fresh_observation_from_the_staying_client(self):
        with tempfile.TemporaryDirectory() as root:
            logs = {name: Path(root) / f"{name}.log" for name in ("Server", "ClientA-rejoined", "ClientB")}

            def line(ms, body):
                return f"[2026.12.03-16.00.00:{ms:03}][1]LogZoneProbe: Display: ROJ_{body}\n"

            old = [
                {"name": "ClientA", "endpoint": "127.0.0.1:32100", "zone": ZONE},
                {"name": "ClientB", "endpoint": "127.0.0.1:32101", "zone": ZONE},
            ]
            endpoint = "127.0.0.1:32102"
            logs["Server"].write_text(
                line(1, f"JOIN name=ClientA endpoint=127.0.0.1:32100 zone={ZONE}") +
                line(2, f"JOIN name=ClientB endpoint=127.0.0.1:32101 zone={ZONE}") +
                line(50, f"JOIN name=ClientA endpoint={endpoint} zone={ZONE}"),
                encoding="utf-8",
            )
            observation = f"zone={ZONE} peers=ClientA,ClientB"
            logs["ClientA-rejoined"].write_text(line(75, f"CLIENT pid=12 name=ClientA {observation} receipt=25"),
                                                encoding="utf-8")
            logs["ClientB"].write_text(line(20, f"CLIENT pid=10 name=ClientB {observation} receipt=175"),
                                       encoding="utf-8")
            self.assertIsNone(verify_rejoin(logs, old, 12, 10, endpoint))
            with logs["ClientB"].open("a", encoding="utf-8") as log:
                log.write(line(85, f"CLIENT pid=10 name=ClientB {observation} receipt=200"))
            evidence = verify_rejoin(logs, old, 12, 10, endpoint)
            self.assertEqual(evidence["ClientA"]["receipt"], "25")
            self.assertEqual(evidence["ClientB"]["receipt"], "200")
            with self.assertRaisesRegex(RuntimeError, "Unexpected reconnect joins"):
                verify_rejoin(logs, old, 12, 10, old[0]["endpoint"])


if __name__ == "__main__":
    unittest.main()
