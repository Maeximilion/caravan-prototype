# Run a local dedicated server on Windows

The [local operation probe](https://github.com/Maeximilion/roads-of-jade/issues/20) starts a staged Development Server and two staged Development Clients on one Windows x64 PC. The server listens only on IPv4 loopback, UDP port 18820. Both headless clients join Unreal's `/Engine/Maps/Entry` and exchange requests and receipts with the server.

## Prerequisites

- Start in a fresh Roads of Jade checkout. The probe checkout was `2c605b9f1ac156f83bc9fc790eac3bfd417d61eb`. The run used Windows 11 x64 and PowerShell 7.6.9.
- Use matching Windows x64 server and client stages, including their cooked data and runtime files. Build a stage from your checkout by following [Build and stage](zone-network-probe.md#build-and-stage), which lists the engine, native SDKs and tools. You can also supply an existing complete stage. Keep it outside Git.
- The recorded run uses an existing zone-command stage from Roads of Jade `2f5824986fb06ab975479871ed0ef0b684a57183` and Unreal `5.8.4-release` at `f45729c0b6f097038e72b52d366a62baeca3275b`. This stage predates the character-profile work in the probe checkout. The zone probe source, target definitions and config are unchanged between those revisions.

| Executable in the recorded stage | SHA-256 |
| --- | --- |
| `WindowsServer/RoadsOfJade/Binaries/Win64/RoadsOfJadeServer.exe` | `e15f0d0bd997a41f4c1a2187238358b19f4d796a8c3fadb77739ee4266a8df7a` |
| `WindowsClient/RoadsOfJade/Binaries/Win64/RoadsOfJadeClient.exe` | `57733bd2edbfd9d2f39b9074ad151bf18fad73eaa1e8b74d601f3c776dc41d7b` |

## Start, join and shut down

Run the following in PowerShell from the checkout root. Supply the stage directory containing `WindowsServer` and `WindowsClient`. The clients use Unreal's Development-build exit timer. They exit first so the server can close their connections before its own timer expires. The timers count engine tick time.

```powershell
$stage = (Resolve-Path -LiteralPath (Read-Host 'StagedBuilds directory') -ErrorAction Stop).Path
$serverExe = Join-Path $stage 'WindowsServer/RoadsOfJade/Binaries/Win64/RoadsOfJadeServer.exe'
$clientExe = Join-Path $stage 'WindowsClient/RoadsOfJade/Binaries/Win64/RoadsOfJadeClient.exe'
foreach ($exe in $serverExe, $clientExe) {
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Missing $exe" }
}

$port = 18820
if (Get-NetUDPEndpoint -LocalPort $port -ErrorAction SilentlyContinue) {
    throw "UDP port $port is already in use"
}
$logs = New-Item -ItemType Directory -Path (Join-Path $env:TEMP "roj-local-$([guid]::NewGuid())")
Write-Host "Logs: $($logs.FullName)"

function Start-LocalProbe($exe, $name, $launchArgs) {
    $userDir = Join-Path $logs.FullName $name
    $log = Join-Path $logs.FullName "$name.log"
    $launchArgs += '-unattended', '-nosplash', '-nosound', '-forcelogflush', '-nullrhi',
        ('-UserDir="{0}"' -f $userDir), ('-abslog="{0}"' -f $log)
    $process = Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe) `
        -ArgumentList $launchArgs -WindowStyle Hidden -PassThru -ErrorAction Stop
    $null = $process.Handle
    $process
}

$serverLog = Join-Path $logs.FullName 'Server.log'
$server = Start-LocalProbe $serverExe Server @('/Engine/Maps/Entry', "-port=$port", '-multihome=127.0.0.1', '-seconds=55')
$ready = "ROJ_READY pid=$($server.Id) mode=DedicatedServer server_build=1 zone=/Engine/Maps/Entry"
$deadline = [DateTime]::UtcNow.AddSeconds(15)
do {
    $hasReady = Select-String -LiteralPath $serverLog -SimpleMatch $ready -Quiet -ErrorAction SilentlyContinue
    if ($hasReady) { break }
    if ($server.HasExited -or [DateTime]::UtcNow -gt $deadline) {
        throw "Dedicated server readiness check failed. See $serverLog"
    }
    Start-Sleep -Milliseconds 250
} while ($true)

$clientA = Start-LocalProbe $clientExe ClientA @("127.0.0.1:${port}?Name=ClientA", '-seconds=20')
$clientB = Start-LocalProbe $clientExe ClientB @("127.0.0.1:${port}?Name=ClientB", '-seconds=25')
foreach ($process in $clientA, $clientB, $server) {
    if (-not $process.WaitForExit(75000)) { throw "Timed out waiting for PID $($process.Id). See $logs" }
    if ($process.ExitCode -ne 0) { throw "PID $($process.Id) exited with $($process.ExitCode). See $logs" }
    "PID $($process.Id) exited with code $($process.ExitCode)"
}

Select-String -Path (Join-Path $logs.FullName '*.log') -Pattern 'ROJ_(READY|JOIN|CLIENT) |FPlatformMisc::RequestExit\(0, FEngineLoop::Tick.Benchmarking\)|LogExit: Exiting'
Get-NetUDPEndpoint -LocalPort $port -ErrorAction SilentlyContinue
```

In `Server.log`, look for both `ROJ_JOIN` names with distinct loopback endpoints. Each client log must show its own `ROJ_CLIENT` record with `peers=ClientA,ClientB` and a positive receipt number. Verify the non-forced Unreal exit request and `LogExit: Exiting` in all three logs, exit code 0 for each process, and no remaining UDP endpoint on port 18820. The word `Benchmarking` in the exit log is Unreal's timer call site.

On 3 December 2026 both clients recorded server receipts and both peer names. The server closed the two client connections before its own exit request. All three applications reported `LogExit: Exiting` and returned exit code 0 in the order ClientA, ClientB, Server. Windows reported no remaining test processes and no UDP endpoint on port 18820.

## Limits and costs

- The run exercises two simultaneous connections from one Windows machine. This establishes a tested count of two. Capacity, remote latency, reconnection and Internet play remain outside this result. The sample-specific network measurements are in the [networking probe](zone-network-probe.md).
- The loopback run uses existing hardware, the local runtime and a prebuilt stage. It provisions no external service and consumes no hosting or API quota. Incremental hosting charges were zero. Disk, electricity and hardware costs were outside this check.
- A new source build needs the Epic source access and Windows toolchain described in the build guide. Running the local stage uses no game-service account, WAN endpoint, DNS record, port forwarding or separate database. A remote deployment would require a reachable host, permitted UDP ingress and a separate review of access control, operating requirements and the selected provider's quotas and costs.
