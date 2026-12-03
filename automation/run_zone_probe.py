"""Run the Windows two-client zone probe and verify its three Unreal logs."""

import argparse
import json
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time


GAME = Path(__file__).resolve().parents[1] / "game"
ZONE = "/Engine/Maps/Entry"
PEERS = ("ClientA", "ClientB")
# Command, input, result, and server state (position, supplies) before and after.
EXPECTED_COMMANDS = (
    ("move", "3", "NotAdjacent", "0,1", "0,1"),
    ("practice", "PracticePost", "TargetOutOfReach", "0,1", "0,1"),
    ("move", "1", "Moved", "0,1", "1,1"),
    ("practice", "DecorativePost", "IneligibleTarget", "1,1", "1,1"),
    ("practice", "PracticePost", "SupplyUsed", "1,1", "1,0"),
    ("practice", "PracticePost", "NoSupplies", "1,0", "1,0"),
    ("move", "-1", "OutsidePath", "1,0", "1,0"),
    ("practice", "EmptyStand", "UnknownTarget", "1,0", "1,0"),
)


def markers(log, kind):
    if not log.exists():
        return []
    pattern = rf"LogZoneProbe: (?:Display|Error): ROJ_{kind}(?: ([^\n]*))?\n"
    return [
        dict(field.split("=", 1) for field in match.split() if "=" in field)
        for match in re.findall(pattern, log.read_text(encoding="utf-8-sig", errors="replace"), re.MULTILINE)
    ]


def wait_for(check, processes, deadline, *, idle=time.sleep, expected="the expected Unreal log markers"):
    while time.monotonic() < deadline:
        for name, process in processes.items():
            if process.poll() is not None:
                raise RuntimeError(f"{name} exited with code {process.returncode}")
        result = check()
        if result is not None:
            return result
        idle(min(0.25, max(0, deadline - time.monotonic())))
    raise RuntimeError(f"Timed out waiting for {expected}")


def verify_commands(logs, processes):
    server_records = markers(logs["Server"], "COMMAND")
    if any(record.get("name") not in PEERS for record in server_records):
        raise RuntimeError(f"Unexpected player in server command evidence: {server_records}")

    evidence = {}
    complete = True
    for peer in PEERS:
        records = [record for record in server_records if record["name"] == peer]
        expected = [
            dict(name=peer, command=command, input=value, result=result, before=before, after=after)
            for command, value, result, before, after in EXPECTED_COMMANDS
        ]
        if records != expected[:len(records)]:
            raise RuntimeError(f"{peer} server command evidence differs from expected transitions: {records}")

        receipts = markers(logs[peer], "COMMAND_RECEIPT")
        expected_receipts = [
            dict(pid=str(processes[peer].pid), name=peer, result=row["result"], state=row["after"])
            for row in expected
        ]
        if receipts != expected_receipts[:len(receipts)]:
            raise RuntimeError(f"{peer} client command evidence differs from expected receipts: {receipts}")

        complete &= len(records) == len(receipts) == len(expected)
        evidence[peer] = records
    return evidence if complete else None


def verify_results(logs, processes, *, commands=False, zone=ZONE):
    windows = markers(logs["Server"], "WINDOW")
    rows = markers(logs["Server"], "BYTES")
    counters = {row["name"]: row for row in rows}
    if markers(logs["Server"], "INVALID"):
        raise RuntimeError("Server invalidated the measurement window")
    if len(windows) != 1 or len(rows) != len(PEERS) or counters.keys() != set(PEERS):
        return None

    window = {key: float(value) if key != "ticks" else int(value) for key, value in windows[0].items()}
    if not (window["seconds"] >= 30 and window["ticks"] > 0 and
            0 < window["work_mean_ms"] <= window["work_max_ms"] and
            0 < window["work_p95_ms"] <= window["work_max_ms"] and
            window["interval_p95_ms"] > 0):
        raise RuntimeError(f"Invalid server window: {window}")

    joins = markers(logs["Server"], "JOIN")
    if len(joins) != 2 or {row["name"] for row in joins} != set(PEERS):
        raise RuntimeError(f"Expected exactly two server joins, observed: {joins}")
    if len({row["endpoint"] for row in joins}) != 2 or {row["zone"] for row in joins} != {zone}:
        raise RuntimeError(f"Expected two endpoints in {zone}, observed: {joins}")

    connections = {}
    clients = {}
    for peer in PEERS:
        counter = counters[peer]
        connections[peer] = {
            key: float(value) if key.endswith("_Bps") else int(value)
            for key, value in counter.items() if key != "name"
        }
        if any(connections[peer][key] <= 0 for key in ("in_bytes", "out_bytes", "requests")):
            raise RuntimeError(f"Expected traffic in both directions for {peer}")
        if markers(logs[peer], "RECEIPT_GAP"):
            raise RuntimeError(f"{peer} observed an out-of-sequence server receipt")
        observations = markers(logs[peer], "CLIENT")
        if not observations or int(observations[-1]["receipt"]) < connections[peer]["last_sequence"]:
            return None
        observation = observations[-1]
        if (observation["pid"] != str(processes[peer].pid) or observation["name"] != peer or
                observation["zone"] != zone or observation["peers"] != ",".join(PEERS)):
            raise RuntimeError(f"Unexpected client observation: {observation}")
        clients[peer] = {"pid": int(observation["pid"]), "last_observed_receipt": int(observation["receipt"])}

    result = {"zone": zone, "window": window, "connections": connections, "clients": clients}
    if commands:
        evidence = verify_commands(logs, processes)
        if evidence is None:
            return None
        result["commands"] = evidence
    return result


def run_probe(args, run_dir):
    server_log = run_dir / "Server.log"
    logs = {"Server": server_log, **{name: run_dir / f"{name}.log" for name in PEERS}}
    processes = {}
    deadline = time.monotonic() + args.timeout
    common = ["-unattended", "-nosplash", "-nosound", "-forcelogflush"]
    if args.commands:
        common.append("-RojZoneCommands")
    if args.editor:
        exe = args.editor.resolve()
        project = str(GAME / "RoadsOfJade.uproject")
        server_exe, client_exe = exe, exe
        server_prefix, client_prefix = [project, ZONE, "-server", "-multiprocess"], [project, "-multiprocess"]
    else:
        stage = args.staged_root.resolve()
        binary_dir = Path("RoadsOfJade/Binaries/Win64")
        server_exe = stage / "WindowsServer" / binary_dir / "RoadsOfJadeServer.exe"
        client_exe = stage / "WindowsClient" / binary_dir / "RoadsOfJadeClient.exe"
        server_prefix, client_prefix = [ZONE], []

    def start(name, exe, arguments):
        processes[name] = subprocess.Popen(
            [str(exe), *arguments, *common, f"-abslog={logs[name]}"],
            cwd=exe.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def server_ready():
        records = markers(server_log, "READY")
        if records:
            ready = records[-1]
            if ready != {
                "pid": str(processes["Server"].pid), "mode": "DedicatedServer",
                "server_build": "0" if args.editor else "1", "zone": ZONE,
            }:
                raise RuntimeError(f"Wrong server process, build target or zone: {ready}")
            return ready
        return None

    for exe in {server_exe, client_exe}:
        if not exe.is_file():
            raise FileNotFoundError(f"Missing executable: {exe}")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", args.port))

    try:
        start("Server", server_exe, [*server_prefix, f"-port={args.port}", "-multihome=127.0.0.1", "-nullrhi"])
        ready = wait_for(server_ready, processes, deadline)
        renderer = ["-nullrhi"] if args.renderer == "null" else [
            "-d3d12", "-renderoffscreen", "-windowed", "-resx=640", "-resy=360",
        ]
        for name in PEERS:
            url = f"127.0.0.1:{args.port}?Name={name}"
            mode = ["-game"] if args.editor else []
            start(name, client_exe, [*client_prefix, url, *mode, *renderer, "-ExecCmds=t.MaxFPS 60"])
        result = wait_for(lambda: verify_results(logs, processes, commands=args.commands), processes, deadline)
        result["server"] = {
            "pid": int(ready["pid"]),
            "mode": ready["mode"],
            "target": "Development Editor" if args.editor else "Development Server",
        }
        result["client_target"] = "Development Editor (-game)" if args.editor else "Development Client"
        result["client_renderer"] = args.renderer
        result["loopback_port"] = args.port
        return result
    finally:
        for process in processes.values():
            if process.poll() is None:
                process.terminate()
        for process in processes.values():
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--staged-root", type=Path, help="directory containing WindowsServer and WindowsClient")
    source.add_argument("--editor", type=Path, help="UnrealEditor.exe for the development-only diagnostic")
    parser.add_argument("--port", type=int, default=17777)
    parser.add_argument("--timeout", type=int, default=240, help="whole-run limit in seconds")
    parser.add_argument("--renderer", choices=("null", "d3d12"), default="null")
    parser.add_argument("--commands", action="store_true", help="verify authoritative game commands as well")
    args = parser.parse_args()
    if not (1 <= args.port <= 65535) or args.timeout < 45:
        parser.error("port must be 1–65535 and timeout must be at least 45 seconds")

    runs = GAME / "Saved" / "Spike"
    runs.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-", dir=runs))
    print(f"Logs: {run_dir}", flush=True)
    try:
        result = run_probe(args, run_dir)
    except (OSError, RuntimeError) as error:
        parser.exit(1, f"Zone probe failed: {error}\nSee the per-process logs in {run_dir}\n")
    report = json.dumps(result, indent=2)
    (run_dir / "result.json").write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
