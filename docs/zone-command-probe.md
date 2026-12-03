# Dedicated-server command probe

Work package [MMO-G02-02](https://github.com/Maeximilion/roads-of-jade/issues/16) checks movement, supply use and target eligibility through normal Unreal server RPCs in the two-client zone.

Each synthetic player starts at position 0 with one practice supply. The dedicated server stores both values on that connection's player controller. The owning client submits only the requested destination or target. The server allows a move by one position within 0 through 3. Practice requires the eligible `PracticePost` at position 1 and one available supply. A successful practice spends one supply. The server replies to the requesting client with the outcome and resulting state. The rules and values are fixtures for the spike. The stored state lasts for the controller's lifetime in this process.

## Run

Build and stage the same Unreal 5.8.4 Development targets from this checkout using the [Windows networking probe steps](zone-network-probe.md#build-and-stage). From the repository root, reuse the stage directory from those steps.

```powershell
python automation/run_zone_probe.py --staged-root $stage --commands
```

The runner starts one standalone dedicated server and two external clients on IPv4 loopback. The optional switch enables the command scenario in all three processes. Each client sends the same sequence one request at a time and waits for each reply. The runner requires the expected server transition and the matching receipt from each client process for every step. It keeps all three logs and writes the verified server rows under `commands` in `game/Saved/Spike/run-*/result.json`.

Omit `--commands` to run the original network measurement. For an editor diagnostic use `--editor <UnrealEditor.exe> --commands` in place of the staged executable option.

## Expected transitions per player

The state pairs are `(position, supplies)`.

| Request | Server outcome | Before | After |
| --- | --- | --- | --- |
| Move to 3 | `NotAdjacent` | (0, 1) | (0, 1) |
| Practice at PracticePost | `TargetOutOfReach` | (0, 1) | (0, 1) |
| Move to 1 | `Moved` | (0, 1) | (1, 1) |
| Practice at DecorativePost | `IneligibleTarget` | (1, 1) | (1, 1) |
| Practice at PracticePost | `SupplyUsed` | (1, 1) | (1, 0) |
| Practice at PracticePost | `NoSupplies` | (1, 0) | (1, 0) |
| Move outside the path to −1 | `OutsidePath` | (1, 0) | (1, 0) |
| Practice at EmptyStand | `UnknownTarget` | (1, 0) | (1, 0) |

The movement proof uses logical positions in the empty zone. Physical movement, collision, permanent character storage and production rules require separate game systems.

## Additional checks

Run `RoadsOfJade.ZoneCommands.StateTransitions` in the Unreal Editor Automation window for rule-level coverage, including both path bounds and an independent player state. Run `python -m unittest discover -s tests -p "test_zone_command_evidence.py"` for the log verifier checks.
