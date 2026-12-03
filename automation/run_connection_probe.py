"""Measure local Development game clients with and without loopback impairments."""

import argparse
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
from datetime import datetime
from hashlib import file_digest
from heapq import heappop, heappush
from itertools import count
import json
from math import ceil
from pathlib import Path
import re
import select
import socket
import subprocess
import tempfile
import time

from run_zone_probe import GAME, PEERS, ZONE, markers, verify_results, wait_for


LOOPBACK = "127.0.0.1"
PROFILES = {
    "baseline": (0, 0),
    "latency": (60, 0),
    "loss": (0, 20),
    "reconnect": (0, 0),
}
STAMP = r"^\[(\d{4}\.\d\d\.\d\d-\d\d\.\d\d\.\d\d:\d{3})\]"


def latency_summary(samples):
    ordered = sorted(samples)
    if not ordered:
        raise RuntimeError("No latency samples recorded")
    return {
        "samples": len(ordered),
        "min_ms": round(ordered[0], 3),
        "p95_ms": round(ordered[ceil(len(ordered) * 0.95) - 1], 3),
        "max_ms": round(ordered[-1], 3),
    }


class DatagramCounts:
    def __init__(self):
        self.received = 0
        self.dropped = 0
        self.delays = []

    def summary(self):
        return {
            "received": self.received,
            "dropped": self.dropped,
            "pending": self.received - self.dropped - len(self.delays),
            "relay_delay": latency_summary(self.delays),
        }


class LoopbackLink:
    def __init__(self, sock):
        self.socket = sock
        self.client = None
        self.directions = {"up": DatagramCounts(), "down": DatagramCounts()}

    @property
    def port(self):
        return self.socket.getsockname()[1]

    def summary(self):
        return {name: counts.summary() for name, counts in self.directions.items()}


class LoopbackRelay:
    def __init__(self, stack, server_port, delay_ms, drop_every):
        self.stack = stack
        self.server = (LOOPBACK, server_port)
        self.delay = delay_ms / 1000
        self.drop_every = drop_every
        self.links = {}
        self.pending = []
        self.sequence = count()

    def add_link(self):
        sock = self.stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((LOOPBACK, 0))
        sock.setblocking(False)
        link = self.links[sock] = LoopbackLink(sock)
        return link

    def receive(self, link, source, payload, received):
        if source == self.server:
            target, direction = link.client, "down"
        elif source[0] == LOOPBACK and link.client in (None, source):
            link.client = source
            target, direction = self.server, "up"
        else:
            return
        if target is None:
            return
        counts = link.directions[direction]
        counts.received += 1
        if self.drop_every and counts.received % self.drop_every == 0:
            counts.dropped += 1
            return
        heappush(self.pending, (received + self.delay, next(self.sequence), link.socket,
                                target, payload, received, counts))

    def pump(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            now = time.monotonic()
            while self.pending and self.pending[0][0] <= now:
                _, _, sock, target, payload, received, counts = heappop(self.pending)
                sock.sendto(payload, target)
                counts.delays.append((time.monotonic() - received) * 1000)
            if now >= deadline:
                return
            wake = min(deadline, self.pending[0][0]) if self.pending else deadline
            ready, _, _ = select.select(self.links, [], [], max(0, wake - now))
            for sock in ready:
                try:
                    payload, source = sock.recvfrom(65535)
                except (BlockingIOError, ConnectionResetError):
                    continue
                self.receive(self.links[sock], source, payload, time.monotonic())


def close_game_window(pid):
    """Request the normal close path of this owned game client's window."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    windows = []

    @callback
    def collect(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            window_class = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, window_class, len(window_class))
            if window_class.value == "UnrealWindow":
                windows.append(hwnd)
        return True

    if not user32.EnumWindows(collect, 0) or len(windows) != 1:
        raise RuntimeError(f"Expected one visible Unreal game window for PID {pid}; found {len(windows)}")
    if not user32.PostMessageW(windows[0], 0x0010, 0, 0):  # WM_CLOSE
        raise ctypes.WinError(ctypes.get_last_error())


def log_times(log, message_pattern):
    data = log.read_text(encoding="utf-8-sig", errors="replace")
    return [
        datetime.strptime(stamp, "%Y.%m.%d-%H.%M.%S:%f")
        for stamp in re.findall(STAMP + r"[^\n]*?" + message_pattern, data, flags=re.MULTILINE)
    ]


def command_latency(log):
    # Each receipt handler logs immediately before sending the next command.
    stamps = log_times(log, r"ROJ_COMMAND_RECEIPT ")
    samples = [(end - start).total_seconds() * 1000 for start, end in zip(stamps, stamps[1:])]
    if any(sample < 0 for sample in samples):
        raise RuntimeError(f"Unreal command log time regressed in {log}")
    return latency_summary(samples)


def closed_connection(log, endpoint):
    lines = log.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    closed_at = None
    for index, line in enumerate(lines):
        if "UNetConnection::Close:" in line and f"RemoteAddr: {endpoint}," in line:
            closed_at = index
        if f"UNetDriver::RemoveClientConnection - Removed address {endpoint} " in line and closed_at is not None:
            if not any("Result=ControlChannelClose," in row for row in lines[closed_at:index]):
                raise RuntimeError(f"No normal control-channel close for {endpoint}")
            return line
    return None


def verify_rejoin(logs, previous, pid, peer_pid, endpoint):
    server, joined = logs["Server"], logs["ClientA-rejoined"]
    joins = markers(server, "JOIN")
    if joins == previous:
        return None
    if joins != [*previous, {"name": "ClientA", "endpoint": endpoint, "zone": ZONE}]:
        raise RuntimeError(f"Unexpected reconnect joins: {joins}")

    if markers(joined, "RECEIPT_GAP") or markers(logs["ClientB"], "RECEIPT_GAP"):
        raise RuntimeError("A client observed a receipt gap during reconnect")

    observations = {name: markers(logs[name], "CLIENT") for name in ("ClientA-rejoined", "ClientB")}
    if not all(observations.values()):
        return None
    a, b = (observations[name][-1] for name in ("ClientA-rejoined", "ClientB"))
    join_time = log_times(server, r"ROJ_JOIN name=ClientA ")[-1]
    peer_times = log_times(logs["ClientB"], rf"ROJ_CLIENT .* receipt={int(b['receipt'])}\s*$")
    if not peer_times or peer_times[-1] <= join_time or int(a["receipt"]) < 25:
        return None
    expected = (("ClientA", pid, a), ("ClientB", peer_pid, b))
    for name, owner, latest in expected:
        if (latest["pid"], latest["name"], latest["zone"], latest["peers"]) != (
                str(owner), name, ZONE, ",".join(PEERS)):
            raise RuntimeError(f"Unexpected reconnect client observation: {latest}")
    return {"ClientA": a, "ClientB": b}


def run_profile(executables, profile, port, timeout, folder, rev, hashes):
    delay, drop_every = PROFILES[profile]
    deadline = time.monotonic() + timeout
    processes, logs = {}, {}

    def start(name, target, arguments):
        exe = executables[target]
        logs[name] = folder / f"{name}.log"
        fixture = [] if name == "ClientA-rejoined" else ["-RojZoneCommands"]
        process = subprocess.Popen(
            [str(exe), *arguments, "-unattended", "-nosplash", "-nosound",
             "-forcelogflush", *fixture, f"-abslog={logs[name]}",
             f"-UserDir={folder / name}"],
            cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        processes[name] = process
        return process

    def start_client(name, peer, link):
        return start(name, "Client", [
            f"{LOOPBACK}:{link.port}?Name={peer}", "-d3d12", "-windowed", "-resx=640",
            "-resy=360", "-ExecCmds=t.MaxFPS 60",
        ])

    with ExitStack() as stack:
        relay = LoopbackRelay(stack, port, delay, drop_every)
        links = {peer: relay.add_link() for peer in PEERS}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((LOOPBACK, port))
        try:
            server = start("Server", "Server", [ZONE, f"-port={port}", f"-multihome={LOOPBACK}", "-nullrhi"])
            ready = wait_for(lambda: next(iter(markers(logs["Server"], "READY")), None),
                             processes, deadline, expected="the Development Server")
            if ready != {"pid": str(server.pid), "mode": "DedicatedServer",
                         "server_build": "1", "zone": ZONE}:
                raise RuntimeError(f"Wrong server process, build target or zone: {ready}")
            for peer, link in links.items():
                start_client(peer, peer, link)
            result = wait_for(lambda: verify_results(logs, processes, commands=True),
                              processes, deadline, idle=relay.pump, expected="the two-client sample and command receipts")
            joins = markers(logs["Server"], "JOIN")
            if {row["name"]: row["endpoint"] for row in joins} != {
                    peer: f"{LOOPBACK}:{link.port}" for peer, link in links.items()}:
                raise RuntimeError(f"Server joined unexpected relay endpoints: {joins}")
            result.update({
                "profile": profile,
                "parameters": {"one_way_delay_ms": delay, "drop_every": drop_every,
                               "server_port": port, "timeout_s": timeout},
                "build_revision": rev,
                "sha256": hashes,
                "server_pid": server.pid,
                "joins": joins,
                "tick_rate_hz": result["window"]["ticks"] / result["window"]["seconds"],
                "command_round_trip": {peer: command_latency(logs[peer]) for peer in PEERS},
                "corrections": {peer: sum(row["before"] == row["after"] for row in rows)
                                for peer, rows in result["commands"].items()},
            })

            if profile == "reconnect":
                endpoint = f"{LOOPBACK}:{links['ClientA'].port}"
                original = processes["ClientA"]
                started = time.monotonic()
                close_game_window(original.pid)
                active = {name: processes[name] for name in ("Server", "ClientB")}

                def normal_close():
                    if original.poll() not in (0, None):
                        raise RuntimeError(f"ClientA failed to exit cleanly: {original.returncode}")
                    if original.returncode == 0:
                        return closed_connection(logs["Server"], endpoint)
                    return None

                close_line = wait_for(normal_close, active, deadline, idle=relay.pump,
                                      expected="ClientA to exit and its control channel to close")
                links["ClientA-rejoined"] = link = relay.add_link()
                reconnect_started = time.monotonic()
                new_client = start_client("ClientA-rejoined", "ClientA", link)
                observation = wait_for(
                    lambda: verify_rejoin(logs, joins, new_client.pid, active["ClientB"].pid,
                                          f"{LOOPBACK}:{link.port}"),
                    active | {"ClientA-rejoined": new_client}, deadline, idle=relay.pump,
                    expected="both clients to observe the rejoined session",
                )
                finished = time.monotonic()
                result["reconnect"] = {
                    "old_pid": original.pid,
                    "new_pid": new_client.pid,
                    "peer_pid": processes["ClientB"].pid,
                    "old_client_exit_code": original.returncode,
                    "old_endpoint": endpoint,
                    "new_endpoint": f"{LOOPBACK}:{link.port}",
                    "server_close_log": close_line,
                    "close_to_verified_s": round(finished - started, 3),
                    "relaunch_to_verified_s": round(finished - reconnect_started, 3),
                    "observations": observation,
                }

            result["relay"] = {name: link.summary() for name, link in links.items()}
            return result
        finally:
            for process in processes.values():
                if process.poll() is None:
                    process.terminate()
            for process in processes.values():
                process.wait(timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged-root", type=Path, required=True)
    parser.add_argument("--build-revision", required=True, help="known source commit of the staged binaries")
    parser.add_argument("--profile", choices=PROFILES, action="append", help="repeat to select profiles")
    parser.add_argument("--port", type=int, default=17817)
    parser.add_argument("--timeout", type=int, default=150, help="whole-profile limit in seconds")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.timeout < 45:
        parser.error("port must be 1–65535 and timeout must be at least 45 seconds")
    if not re.fullmatch(r"[a-fA-F0-9]{40}", args.build_revision):
        parser.error("--build-revision requires a full Git commit SHA")
    if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        parser.error("the Development targets and normal window-close probe require Windows")
    executables = {
        target: args.staged_root.resolve() / f"Windows{target}" / "RoadsOfJade" / "Binaries" /
        "Win64" / f"RoadsOfJade{target}.exe"
        for target in ("Server", "Client")
    }
    hashes = {}
    for target, path in executables.items():
        with path.open("rb") as binary:
            hashes[target] = file_digest(binary, "sha256").hexdigest()

    runs = GAME / "Saved" / "ConnectionProbe"
    runs.mkdir(parents=True, exist_ok=True)
    for profile in args.profile or PROFILES:
        folder = Path(tempfile.mkdtemp(prefix=f"{profile}-", dir=runs))
        print(f"{profile}: {folder}", flush=True)
        try:
            result = run_profile(executables, profile, args.port, args.timeout, folder,
                                 args.build_revision, hashes)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            parser.exit(1, f"Connection probe failed: {error}\nSee the per-process logs in {folder}\n")
        (folder / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"{profile}: {result['tick_rate_hz']:.3f} Hz", flush=True)


if __name__ == "__main__":
    main()
