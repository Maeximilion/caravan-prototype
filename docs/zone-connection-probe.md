# Local connection, latency and recovery probe

[MMO-G02-03](https://github.com/Maeximilion/roads-of-jade/issues/17) uses one standalone Development dedicated server and two standalone Development clients. The clients join the same zone and exchange ordered receipts. The server verifies the eight actions from the [authoritative command probe](zone-command-probe.md#expected-transitions-per-player) for each original connection.

## Reproduce the session

Use the Win64 Development Server and Client staged according to the [engine build and stage instructions](zone-network-probe.md#build-and-stage). Pass the full source revision used to build those executables. Python 3.11 or newer is sufficient for the runner. Run from the repository root in an interactive Windows session, where the runner can close its own Unreal client window for the reconnect trial.

```powershell
python automation/run_connection_probe.py --staged-root $stage --build-revision $buildRevision
```

By default the runner executes all four profiles in order. Repeat `--profile` to select individual cases. Use `--port` if UDP port 17817 is occupied and `--timeout` to change the 150-second limit per case. The server and relay sockets bind IPv4 loopback. The server uses NullRHI, and both clients use D3D12 at 640 × 360 with a 60 FPS cap.

| Profile | Extra one-way relay delay | Relay packet loss | Action |
| --- | ---: | ---: | --- |
| Baseline | 0 ms | 0% | Both clients stay connected. |
| Latency | 60 ms | 0% | Both clients stay connected. |
| Loss | 0 ms | Every 20th packet per peer per direction | Both clients stay connected. |
| Reconnect | 0 ms | 0% | Close ClientA normally after sampling. Start a fresh ClientA process while ClientB stays connected. |

Each peer uses a distinct loopback relay socket. The same relay path runs in every profile, including the baseline. The loss counter starts at the first relayed datagram in each direction and drops that direction's 20th, 40th, and subsequent multiples of 20. The relay records actual drop counts and userspace receive-to-forward delays. Datagrams still queued when measurement ends are reported separately. Packet arrival, OS scheduling and Unreal retransmissions can vary between runs.

Every attempt keeps per-process logs under `game/Saved/ConnectionProbe/<profile>-*/`. Successful attempts also write `result.json` with the supplied build revision, computed executable SHA-256 values, profile parameters and measurements. The runner stops and waits for its own processes when a case ends.

### Measurements

- **Tick rate and traffic.** The server warms up for at least 5 seconds and samples at least 30 seconds with both original connections. Tick rate is ticks divided by elapsed sample time. World tick work and each peer's incoming and outgoing traffic use the [server's established counters](zone-network-probe.md#measurement-method). These counters describe the server connection, while relay counts cover startup, sampling and the end of the observation or reconnect.
- **Application latency.** Each command receipt triggers the next command immediately. The seven intervals between the eight timestamped receipts per client estimate command round-trip time including frame scheduling, log overhead and retransmissions. The first command is excluded because its send time is unavailable. The fixed relay delay is independently measured per direction.
- **Authoritative corrections.** Count the commands whose proposed action was rejected and whose authoritative position and supply remained unchanged. Match every result and resulting state to the owning client's receipt. This empty-zone fixture measures logical corrections. It has no pawn movement, prediction or visual smoothing.
- **Normal reconnect.** After the stable sample, request a normal window close for the owned ClientA process. Verify exit code zero and the server's control-channel close and removal of the old endpoint. Launch a new ClientA on a new relay endpoint. Require at least 25 ordered probe receipts from the fresh client and a fresh observation of both peers from the original ClientB. The reconnect time includes process startup, map load and this verification period. The rejoined client runs ordered probes and skips the startup command fixture. Command corrections are measured on the original connections.

## Windows results on 3 December 2026

The three processes ran on one Windows 11 x64 machine with a Ryzen 9 7950X3D and RTX 4080. The Development stage came from the [#16 command probe](https://github.com/Maeximilion/roads-of-jade/pull/126), source commit `2f5824986fb06ab975479871ed0ef0b684a57183`. It used UE 5.8.4 source commit `f45729c0b6f097038e72b52d366a62baeca3275b`. The two executable hashes matched their UnrealBuildTool outputs before measurement.

| Executable | SHA-256 |
| --- | --- |
| `RoadsOfJadeServer.exe` | `e15f0d0bd997a41f4c1a2187238358b19f4d796a8c3fadb77739ee4266a8df7a` |
| `RoadsOfJadeClient.exe` | `57733bd2edbfd9d2f39b9074ad151bf18fad73eaa1e8b74d601f3c776dc41d7b` |

| Profile | Window (s) | Ticks | Tick rate (Hz) | World tick P95 (ms) | Command RTT P95 A / B (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | 30.016959 | 911 | 30.350 | 0.503 | 13 / 12 |
| Latency | 30.004562 | 911 | 30.362 | 0.466 | 167 / 168 |
| Loss | 30.024335 | 910 | 30.309 | 0.480 | 14 / 14 |
| Reconnect, before close | 30.021027 | 908 | 30.245 | 0.484 | 13 / 14 |

| Profile | ClientA in / out (B/s) | ClientB in / out (B/s) |
| --- | ---: | ---: |
| Baseline | 1581.439 / 1397.277 | 1590.767 / 1397.277 |
| Latency | 1564.762 / 1371.825 | 1554.330 / 1362.226 |
| Loss | 1369.689 / 1268.305 | 1374.618 / 1288.088 |
| Reconnect, before close | 1562.571 / 1392.824 | 1553.245 / 1392.824 |

All stable windows returned 150 ordered probe requests and six authoritative corrections out of eight scripted commands per client. The latency run added 60.536–60.547 ms relay P95 per path. The loss relay discarded 232 of 4683 datagrams (4.95%) across the four paths. All eight command receipts arrived per peer in the loss run. Its seven timed intervals per client give limited coverage of retransmission delays.

ClientA exited normally, joined on a new endpoint and reached receipt 25. ClientB remained on its original process and connection and observed both peers at receipt 250. Verification completed 14.695 seconds after the window-close request and 12.934 seconds after starting the new process. No probe processes from that run remained.

| Result | SHA-256 of local `result.json` |
| --- | --- |
| Baseline | `6f1d301b9d92e038801c4ede2d40a0ce05ebcf07d286613a428e01be1a940693` |
| Latency | `c3a03ce12f6477f35613ae975e52caa864689cf9e755eace1836f5299d80f6d2` |
| Loss | `17e1666707386285057b7c8afb4eb709d6d135cbc00e1ce6dbde8aabe10e7781` |
| Reconnect | `e2b680697ec66ef5a367dec355670711c6c1ea6667d9f0377046dd8c79531298` |

The measurements describe this empty two-player zone on a single lab machine. They give a starting point for the later WAN, larger population and frame-time measurements.

## Later zone handoff

Start with one EU realm, one open channel and one shared instance of each place. Measure streaming between areas on one authoritative process first. Keep social identity and connection attached to the same realm while the client loads. Friends in the same region and at the same position should reach the same population.

For a future crossing between processes, reserve destination capacity for the crossing before the loading screen and record a transfer ID. The source remains authoritative while the destination prepares the arrival. If the destination is full, keep the party at the source and return a clear outcome. When the destination is ready, commit the authoritative owner and location together for the character, trade mount and cargo. The destination can activate only against the committed transfer. The old authority relinquishes writes. Repeated handoff acknowledgements or login attempts resolve to the same committed owner and location without spawning another mount or cargo copy.

On disconnect, resolve the saved transfer for the authenticated character when they log in again. Before the commit, restore the source or resume its pending transfer. After the commit, send the player to the destination and continue the arrival. Store combat and hot-cargo expiry against authoritative time and carry it through preparation, commit, rollback and relogin. The loading screen and capacity wait preserve the remaining restrictions until their original expiry.

Exercise a shared crossing with friends at the same destination, a full target zone, an interruption on either side of the commit, and repeated relogins with a delayed acknowledgement. For each attempt, verify one active owner and one location for every trade mount and cargo item, unchanged expiry timestamps and the correct realm and zone on arrival. The local reconnect above exercises a new connection to the same process. The persistent handoff and realm cases require their own implementation and tests.
