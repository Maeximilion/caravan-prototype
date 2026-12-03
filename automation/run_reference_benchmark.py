"""Run the two-client D3D12 frame-time benchmark on staged Windows builds."""

import argparse
import csv
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import socket
import statistics
import struct
import subprocess
import tempfile
import time

from run_zone_probe import PEERS, markers, verify_results, wait_for


MAPS = ("QuietRoute", "DenseRoute")
WARMUP = 7200
SAMPLE = 6000
CAPTURE = 13800
QUALITY_GROUPS = (
    "ViewDistance", "AntiAliasing", "Shadow", "GlobalIllumination", "Reflection",
    "PostProcess", "Texture", "Effects", "Foliage", "Shading", "Landscape",
)
CVARS = {
    "r.ScreenPercentage": "100",
    "r.SecondaryScreenPercentage.GameViewport": "100",
    "r.DynamicRes.OperationMode": "0",
    "t.MaxFPS": "0",
    "r.VSync": "0",
    "t.IdleWhenNotForeground": "0",
    "r.AntiAliasingMethod": "1",
    "r.Nanite": "0",
    "r.DynamicGlobalIlluminationMethod": "0",
    "r.ReflectionMethod": "0",
    "r.Shadow.Virtual.Enable": "0",
}
CHECKS = {"r.SetRes": "1920x1080w", **CVARS,
          **{f"sg.{group}Quality": "0" for group in QUALITY_GROUPS}}


def summarize_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        header, *frames = csv.reader(stream)
    if frames and frames[-1][:1] == ["[HasHeaderRowAtEnd]"]:
        final_header = frames[-2]
        if final_header[:len(header)] != header:
            raise ValueError(f"CSV headers disagree in {path}")
        header, frames = final_header, frames[:-2]
    if len(frames) != CAPTURE:
        raise ValueError(f"Expected {CAPTURE} CSV frames, found {len(frames)} in {path}")

    def sample(name):
        index = header.index(name)
        values = [float(frame[index]) for frame in frames[WARMUP:WARMUP + SAMPLE]]
        if any(not math.isfinite(value) or value <= 0 for value in values):
            raise ValueError(f"Invalid settled {name} series in {path}")
        return values

    times = sorted(sample("FrameTime"))
    return {
        "sample_frames": SAMPLE,
        "duration_s": sum(times) / 1000,
        "mean_fps": 1000 / statistics.mean(times),
        "p95_ms": times[math.ceil(0.95 * SAMPLE) - 1],
        "p99_ms": times[math.ceil(0.99 * SAMPLE) - 1],
        "one_percent_low_fps": 1000 / statistics.mean(times[-math.ceil(0.01 * SAMPLE):]),
        "max_ms": times[-1],
        "over_33_3_ms": sum(value > 33.3 for value in times),
        "over_50_ms": sum(value > 50 for value in times),
        "median": {
            name: statistics.median(sample(name)) for name in (
                "GameThreadTime", "RenderThreadTime", "RHIThreadTime", "GPUTime", "RHI/DrawCalls"
            )
        },
    }


def gpu_adapter(log):
    text = log.read_text(encoding="utf-8-sig", errors="replace")
    chosen = re.search(r"Chosen D3D12 Adapter Id = (\d+)", text)
    adapter = chosen and re.search(rf"Found D3D12 adapter {chosen[1]}: (.+?) \(VendorId:", text)
    if not adapter:
        raise ValueError(f"Missing D3D12 adapter evidence in {log}")
    return adapter[1]


def verify_video(log, screenshots):
    text = log.read_text(encoding="utf-8-sig", errors="replace")
    for name, value in CHECKS.items():
        if not re.search(rf'(?:^|\]){re.escape(name)} = "{value}"(?:\s+LastSetBy:|\s*$)', text, re.MULTILINE):
            raise ValueError(f"Missing {name} = {value} in {log}")
    if len(screenshots) != 2:
        raise ValueError(f"Expected two viewport screenshots, found {len(screenshots)}")
    for path in screenshots:
        with path.open("rb") as stream:
            header = stream.read(24)
        if (header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
                or len(header) != 24 or struct.unpack(">II", header[16:24]) != (1920, 1080)):
            raise ValueError(f"Expected a 1920 × 1080 PNG in {path}")


def run(stage, run_dir, map_name, port, client_seconds):
    zone = f"/Game/ReferenceBenchmark/{map_name}"
    binary_dir = Path("RoadsOfJade/Binaries/Win64")
    server = stage / "WindowsServer" / binary_dir / "RoadsOfJadeServer.exe"
    client = stage / "WindowsClient" / binary_dir / "RoadsOfJadeClient.exe"
    executables = {"Server": server, **dict.fromkeys(PEERS, client)}
    logs = {name: run_dir / f"{name}.log" for name in executables}
    digests = {}
    for exe in (server, client):
        with exe.open("rb") as stream:
            digests[exe.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))

    processes = {}
    launch = {}
    deadline = time.monotonic() + 40

    def start(name, arguments):
        exe = executables[name]
        command = [str(exe), *arguments, "-unattended", "-NoCrashDialog", "-NoSplash",
                   "-NoSound", "-NoWriteUserSettings", "-NoTrace",
                   f"-UserDir={run_dir / name}", f"-abslog={logs[name]}"]
        with (run_dir / f"{name}.stdout").open("wb") as stream:
            process = subprocess.Popen(command, cwd=exe.parent, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
        processes[name] = process
        launch[name] = {"pid": process.pid, "arguments": command}
        (run_dir / "launch.json").write_text(json.dumps(launch, indent=2) + "\n", encoding="utf-8")

    video = ["-D3D12", "-RenderOffScreen", "-Windowed", "-ForceRes",
             "-ResX=1920", "-ResY=1080", "-NoVSync", "-graphicsadapter=0"]
    settings = ["Scalability 0", *(f"{name} {value}" for name, value in CVARS.items())]
    diagnostics = ("shot", "r.DumpRenderTargetPoolMemory", *CHECKS)
    commands = ",".join(f"{1500 + index}:{command}" for index, command in enumerate(diagnostics))
    try:
        start("Server", [zone, f"-port={port}", "-multihome=127.0.0.1", "-NullRHI", f"-seconds={client_seconds + 16}"])
        ready = wait_for(lambda: next(iter(markers(logs["Server"], "READY")), None),
                         processes, deadline, expected="the server ready marker")
        if ready != {"pid": str(processes["Server"].pid), "mode": "DedicatedServer",
                     "server_build": "1", "zone": zone}:
            raise RuntimeError(f"Unexpected server readiness marker: {ready}")
        start("ClientB", [f"127.0.0.1:{port}?Name=ClientB", *video, f"-seconds={client_seconds + 7}",
                          "-ExecCmds=" + ",".join(settings)])
        wait_for(lambda: next(iter(markers(logs["Server"], "JOIN")), None),
                 processes, deadline, expected="the first client join")
        capture = [*settings, "CSVProfile STARTFILE=ClientA.csv", f"CSVProfile FRAMES={CAPTURE}"]
        start("ClientA", [f"127.0.0.1:{port}?Name=ClientA", *video, f"-seconds={client_seconds}",
                          "-csvCompression=0", f"-csvExecCmds={commands},13500:shot",
                          "-ExecCmds=" + ",".join(capture)])
        for name in ("ClientA", "ClientB", "Server"):
            if processes[name].wait(timeout=client_seconds + 27):
                raise RuntimeError(f"{name} exited with code {processes[name].returncode}")
    finally:
        for process in reversed(processes.values()):
            if process.poll() is None:
                process.terminate()
        for process in processes.values():
            process.wait(timeout=10)

    evidence = verify_results(logs, processes, zone=zone)
    if evidence is None:
        raise RuntimeError(f"Incomplete server or client measurements in {run_dir}")
    adapters = {name: gpu_adapter(logs[name]) for name in PEERS}
    if len(set(adapters.values())) != 1:
        raise ValueError(f"Clients selected different D3D12 adapters: {adapters}")
    saved = run_dir / "ClientA/Saved"
    verify_video(logs["ClientA"], list((saved / "Screenshots").rglob("*.png")))
    return {"build_sha256": digests, "gpu_adapters": adapters, "network": evidence,
            "client_a": summarize_csv(saved / "Profiling/CSV/ClientA.csv")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="directory for local evidence")
    parser.add_argument("--map", choices=MAPS, required=True)
    parser.add_argument("--port", type=int, default=18831)
    parser.add_argument("--client-seconds", type=int, default=48, help="measured client exit timer")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1–65535")
    if args.client_seconds <= 0:
        parser.error("client-seconds must be positive")
    args.output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix=f"{datetime.now():%Y%m%d-%H%M%S}-{args.map}-",
                                   dir=args.output.resolve()))
    print(f"Evidence directory: {run_dir}", flush=True)
    try:
        result = run(args.staged_root.resolve(), run_dir, args.map, args.port, args.client_seconds)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"Benchmark failed: {error}\nSee the per-process logs in {run_dir}\n")
    report = json.dumps(result, indent=2)
    (run_dir / "result.json").write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
