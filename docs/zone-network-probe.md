# Windows engine and networking probe

Work package [MMO-G02-01](https://github.com/Maeximilion/roads-of-jade/issues/15) exercises one headless Unreal server and two client processes. The clients join the same empty zone, see both replicated player names, and exchange ordered requests and receipts with the authority. The probe uses Unreal's supplied `/Engine/Maps/Entry` as its zone, so there is no project map to import or generate.

## Build and stage

Use Windows x64, Git, Python 3.11 or newer, Visual Studio 2022 with the C++ toolchain, the native .NET Framework SDK, and an Epic Unreal Engine source checkout with its dependencies set up and a built Development Editor. The pinned engine is `5.8.4-release` at `f45729c0b6f097038e72b52d366a62baeca3275b`. The verified toolchain is MSVC 14.44.35222, Windows SDK 10.0.22621.0, and Unreal's bundled .NET SDK 10.0. Epic requires a linked account for its GitHub source. See [building Unreal from source](https://dev.epicgames.com/documentation/en-us/unreal-engine/building-unreal-engine-from-source) and [setting up dedicated servers](https://dev.epicgames.com/documentation/en-us/unreal-engine/setting-up-dedicated-servers-in-unreal-engine).

Run from a PowerShell at the repository root. The native .NET Framework SDK is a separate build prerequisite from the bundled .NET 10 SDK. UBT can find a suitably registered Framework SDK directly. For an external AutoSDK, supply its root in the same PowerShell session before building. The verified external installation has `Include/um/mscoree.h` and `Lib/um/x64/mscoree.lib` under `HostWin64/Win64/Windows Kits/NETFXSDK/4.6.2` in that root. Keep the engine tree, SDKs and staged outputs out of Git.

```powershell
$engine = (Resolve-Path -LiteralPath (Read-Host 'Unreal source checkout') -ErrorAction Stop).Path
$autoSdk = Read-Host 'External AutoSDK root (leave blank for a registered native Framework SDK)'
if ($autoSdk) {
    $env:UE_SDKS_ROOT = (Resolve-Path -LiteralPath $autoSdk -ErrorAction Stop).Path
}
$project = (Resolve-Path 'game/RoadsOfJade.uproject').Path
$stage = Join-Path (Split-Path $project) 'Saved/StagedBuilds'
$engineRevision = git -C $engine rev-parse --verify HEAD
if ($engineRevision -ne 'f45729c0b6f097038e72b52d366a62baeca3275b') { throw 'Unexpected Unreal revision' }

$build = Join-Path $engine 'Engine/Build/BatchFiles/Build.bat'
foreach ($target in 'RoadsOfJadeEditor', 'RoadsOfJadeServer', 'RoadsOfJadeClient') {
    & $build $target Win64 Development "-Project=$project" -Compiler=VisualStudio2022 `
        -MaxParallelActions=12 -UBADisableRemote -NoXGE -NoFASTBuild -NoSNDBS
    if ($LASTEXITCODE -ne 0) { throw "UnrealBuildTool failed for $target" }
}

& $build UnrealPak Win64 Development -Compiler=VisualStudio2022 `
    -MaxParallelActions=12 -UBADisableRemote -NoXGE -NoFASTBuild -NoSNDBS
if ($LASTEXITCODE -ne 0) { throw 'UnrealBuildTool failed for UnrealPak' }

$editorCmd = Join-Path $engine 'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
& $editorCmd $project -run=cook '-targetplatform=WindowsServer+WindowsClient' `
    '-map=/Engine/Maps/Entry' -unattended -NoP4 -NoSound -multiprocess -stdout -FullStdOutLogOutput
if ($LASTEXITCODE -ne 0) { throw 'Cook failed' }

$uat = Join-Path $engine 'Engine/Build/BatchFiles/RunUAT.bat'
& $uat BuildCookRun "-project=$project" -noP4 -unattended -skipbuild -skipcook `
    -stage -pak -iostore -server -client -platform=Win64 -serverplatform=Win64 `
    -clientconfig=Development -serverconfig=Development -nodebuginfo -nobootstrapexe `
    '-map=/Engine/Maps/Entry' "-stagingdirectory=$stage"
if ($LASTEXITCODE -ne 0) { throw 'Stage failed' }
```

## Run and verify

```powershell
python automation/run_zone_probe.py --staged-root $stage
if ($LASTEXITCODE -ne 0) { throw 'NullRHI probe failed' }
python automation/run_zone_probe.py --staged-root $stage --renderer d3d12
if ($LASTEXITCODE -ne 0) { throw 'D3D12 probe failed' }
```

The first run uses NullRHI on the clients for the networking measurement. The second runs the same test with D3D12 offscreen at 640 × 360. Both use a NullRHI server. The runner caps client frame rate at 60 FPS and binds the server to IPv4 loopback, UDP port 17777 by default. Give a free `--port` if needed. If a first launch needs more time for caches, adjust the total `--timeout` in seconds.

Every attempt preserves its logs under `game/Saved/Spike/run-*`, and every successful attempt also writes `result.json`. The runner checks the actual process IDs, build type, the two distinct server endpoints, the zone package on all three processes, and the clients' receipt sequence. It stops its three processes when it finishes. A timeout or invalidated sample returns a failing exit code and leaves the logs for diagnosis.

For a faster diagnostic while preparing a staged build, use `python automation/run_zone_probe.py --editor (Join-Path $engine 'Engine/Binaries/Win64/UnrealEditor.exe')`. That starts a headless dedicated server in the **Development Editor** executable with `-server` and two external editor executables with `-game`. The standalone route requires the built **Development Server** executable and verifies `UE_SERVER=1` in its runtime log.

For the separate game-command scenario, see the [dedicated-server command probe](zone-command-probe.md).
For latency, loss and normal reconnect, see the [local connection probe](zone-connection-probe.md).

## Measurement method

- The server waits for two named connections that have both sent a valid request, then warms up for at least 5 seconds and samples for at least 30 seconds. Each client attempts one small reliable RPC every 0.2 game seconds. The authoritative controller enforces sequential request numbers and acknowledges each accepted request. Leaving or replacing either connection during sampling invalidates the run.
- **World tick duration (ms)** is monotonic wall time from Unreal's `OnWorldTickStart` to `OnWorldTickEnd` on the same thread, including network dispatch and flush inside `UWorld::Tick`. The report shows the mean, nearest-rank P95 and maximum. The separately reported interval P95 measures start to start and reflects the 30 Hz rate cap, scheduling and work outside the world tick. The observed tick rate is tick count divided by window length.
- **Per-client traffic** is the server-side difference in `UNetConnection::InTotalBytes` and `OutTotalBytes` across that window. Unreal increments those counters by connection packet data and the configured 28 bytes of packet overhead for this IPv4 UDP driver. Report bytes and decimal bytes per second in both directions. Use a packet capture for on-wire totals, including traffic outside these connection counters.
- `ROJ_READY`, `ROJ_JOIN`, `ROJ_SAMPLE_START`, `ROJ_WINDOW` and `ROJ_BYTES` come from the server. Each client writes its own `ROJ_CLIENT` records after receiving an authority receipt and seeing both replicated names. Its latest recorded receipt number must reach the sequence at the end of the server sample.

## Windows measurements on 3 December 2026

All three processes ran on one Windows 11 x64 machine over IPv4 loopback. The server used `NullRHI`. Both staged clients joined the same world, saw the two replicated peer names and received the server's ordered receipts. In the D3D12 run each client initialized adapter 0 with offscreen rendering and a requested resolution of 640 × 360. Each staged executable matched its UnrealBuildTool output by SHA-256 before launch.

| Run | Window (s) | Ticks | World tick mean / P95 / max (ms) | Tick interval P95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| Development Server, two Development Clients with NullRHI | 30.008056 | 907 | 0.362046 / 0.426400 / 0.524402 | 33.881202 |
| Development Server, two Development Clients with D3D12 | 30.025207 | 910 | 0.403403 / 0.485297 / 1.008600 | 33.927802 |
| Development Editor diagnostic with two NullRHI `-game` clients | 30.032823 | 900 | 0.398979 / 0.556301 / 0.985898 | 34.233600 |

| Run | Client | Client → server (B) | Server → client (B) | Client → server (B/s) | Server → client (B/s) | Accepted RPCs |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Staged NullRHI | ClientA | 47,270 | 41,748 | 1,575.244 | 1,391.226 | 150 |
| Staged NullRHI | ClientB | 47,230 | 41,759 | 1,573.911 | 1,391.593 | 150 |
| Staged D3D12 | ClientA | 47,110 | 41,887 | 1,569.015 | 1,395.061 | 150 |
| Staged D3D12 | ClientB | 47,390 | 41,887 | 1,578.341 | 1,395.061 | 150 |
| Editor diagnostic | ClientA | 47,150 | 41,494 | 1,569.949 | 1,381.622 | 150 |
| Editor diagnostic | ClientB | 47,270 | 41,494 | 1,573.945 | 1,381.622 | 150 |

The staged server reported `DedicatedServer` and `server_build=1`. Its two join records had distinct loopback endpoints. In the D3D12 run the final server sequences for ClientA and ClientB were 176 and 175. Their own logs confirmed sequences 200 and 175 respectively while still seeing both players. The Editor diagnostic reported `server_build=0` and ran while the standalone server was compiling.

Build, cook, stage and both staged launcher runs returned exit code 0. Cook reported five warnings about the optional null online subsystem and default ACL animation compression assets. The empty zone uses the direct IP driver and has no animated content.

## Engine and network decision

Use UE 5.8.4 with native C++ and the stock `IpNetDriver` for the two-player zone prototype. Both staged runs sustained approximately 30 ticks per second. P95 world work was below 0.5 ms and traffic stayed below 1.6 kB/s incoming and 1.4 kB/s outgoing per client in this workload. The measured scope is an empty zone with two synthetic players, sparse reliable RPCs and local loopback. WAN behavior, production zone load and player capacity require dedicated measurements. The client frame-time test is tracked in [#18](https://github.com/Maeximilion/roads-of-jade/issues/18).
