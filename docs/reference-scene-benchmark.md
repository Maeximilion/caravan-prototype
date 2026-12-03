# G02 client frame-time benchmark

The [G02 measurement scope](https://github.com/Maeximilion/roads-of-jade/issues/18#issuecomment-7360834675) uses synthetic geometry on a development PC. Both maps have the same straight corridor, ground, directional light and end marker. The corridor follows +X for 40.4 metres from the player start to the centre of the end marker. The fixed camera has a position of `(-1000, 0, 180)` cm and faces +X on both maps. Each client starts in the spectator view and receives no input.

| Map | Geometry | Local processes |
| --- | --- | --- |
| `QuietRoute` | 22 static boxes including ground, posts and end marker | One dedicated server and two D3D12 clients |
| `DenseRoute` | The same corridor and 120 additional static boxes of four heights | One dedicated server and two D3D12 clients |

Each client attempts one small reliable probe RPC every 0.2 game seconds. The server verifies the order and sends receipts. Both clients render the same map at the same settings. The added boxes provide a graphics workload. The server captures requests and connection traffic over its own 30-second window.

## Build and stage

Follow [Build and stage](zone-network-probe.md#build-and-stage) to prepare matching Windows Development targets and UnrealPak. Generate the maps with the built editor in a separate commandlet process. Start at the repository root with the documented `$engine` and `$project` variables.

```powershell
$editor = Join-Path $engine 'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
$script = (Resolve-Path 'automation/generate_reference_maps.py').Path
& $editor $project -run=pythonscript "-script=$script" '-EnablePlugins=PythonScriptPlugin,EditorScriptingUtilities' -NullRHI -unattended -NoP4 -NoSound -NoSplash -NoCrashDialog -NoLiveCoding
if ($LASTEXITCODE -ne 0) { throw 'Reference map generation failed' }
```

The Python source is the editable original for the two fixtures. It uses the engine's supplied test cube by reference. Generated maps stay under `game/Content/ReferenceBenchmark/`. In the documented cook and stage commands, set the map argument in both commands to `-map=/Engine/Maps/Entry+/Game/ReferenceBenchmark/QuietRoute+/Game/ReferenceBenchmark/DenseRoute`. Use a separate stage directory so the regular networking probe's stage remains available.

For the first run, the Development programs from [the command probe](zone-command-probe.md) were reused at Roads of Jade `2f5824986fb06ab975479871ed0ef0b684a57183`. The two reference maps were cooked and staged again with Unreal `5.8.4-release` at `f45729c0b6f097038e72b52d366a62baeca3275b`. The staged programs matched the two [documented executable hashes](local-server-operation.md#prerequisites).

## Capture

Run three independent measurements per map. Keep the stage, host activity and settings as consistent as possible. The recorded order was quiet/dense, dense/quiet, quiet/dense.

```powershell
foreach ($map in 'QuietRoute', 'DenseRoute', 'DenseRoute', 'QuietRoute', 'QuietRoute', 'DenseRoute') {
    python automation/run_reference_benchmark.py --staged-root $stage --map $map --output $output
    if ($LASTEXITCODE -ne 0) { throw "Benchmark failed on $map" }
}
```

Set `$output` to a local evidence directory outside Git. Each invocation starts a separate server on IPv4 loopback and two clients. UDP port 18831 must be free. Record the machine's CPU, GPU, VRAM, RAM, Windows version, GPU driver, background programs, game and engine revisions, and the staged content hashes with the local results.

- Both clients use 1920 × 1080 offscreen D3D12, Low scalability, FXAA and 100% primary and secondary resolution. Dynamic resolution, VSync, frame caps, Nanite, Lumen and virtual shadow maps are disabled. The staged build has no frame-generation plugin. FPS comes from the engine's frame durations and describes offscreen rendering.
- Client A captures 13,800 Unreal CSV frame rows. After 7,200 warmup rows, the next 6,000 are measured. Screenshots at capture markers 1,500 and 13,500 bracket the measurement. Check that the selected map and the same view are visible before using the results.
- P95 and P99 use the nearest rank on individual frame durations. The 1% low is 1,000 divided by the mean duration in milliseconds of the 60 slowest frames. The report counts frames above 33.3 and 50 ms and gives the maximum frame duration.
- The script checks the logged client rendering settings, screenshots, adapter selection and matched server/client activity before writing `result.json`. The process timers are sized for the development PC. Increase the measured client timer with `--client-seconds` if a slower run cannot write all 13,800 frames before that client exits. The peer and server timers increase by the same amount.

## Development PC result, 3 December 2026

Three independent windows of 6,000 frames per map met the capture checks. The table gives the median of the three run-level metrics, the longest frame across the map's three runs and the total hitch counts.

| Map | Mean FPS | P95 (ms) | P99 (ms) | 1% low (FPS) | Longest frame (ms) | Frames >33.3 / >50 ms | Median draw calls per frame |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `QuietRoute` | 546.1 | 2.600 | 3.141 | 289.3 | 4.567 | 0 / 0 | 26 |
| `DenseRoute` | 528.5 | 2.542 | 3.033 | 306.8 | 4.599 | 0 / 0 | 35 |

Both clients joined all six sessions and exchanged ordered receipts. The three processes shared one Windows development PC with another editor instance active in the background. The higher draw-call count and lower mean FPS describe this specific fixed-view comparison. The percentile ranges apply to the rendered fixtures on this host. Hardware details, raw frame times, screenshots and server logs are kept with the private measurement record.


## Follow-up measurements

This pass uses a fixed view of a synthetic corridor. For G03, repeat at the same resolution on the playable street with the intended materials, lighting and effects. Record the matched Low and Standard camera path and its start and end marks. G06 adds the dense weather scene. G08 adds the packaged run with real participants. The [release hardware decision](https://github.com/Maeximilion/roads-of-jade/issues/78) covers the weaker reference PC and the published profiles.
