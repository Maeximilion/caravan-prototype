# Character model probe

Work package [MMO-G02-05](https://github.com/Maeximilion/roads-of-jade/issues/19) separates character origin, active job, progression and equipment in the native game module.

| Data | Rule exercised by the probe |
| --- | --- |
| Origin and weapon pool | China is the sole playable row. The prototype pool uses the bow and Tang-inspired hengdao from the [China combat design](https://github.com/Maeximilion/roads-of-jade/issues/23). Weapon selection uses the pool of the character's origin. |
| Job | The same character can select Trader, Hunter or Thief from level 30. A selection writes only the active job. |
| Progress and equipment | Level, experience, attributes, weapon mastery, elements, equipped weapon and armor stay with the character. Light, medium and heavy protection are available with the same origin and equipped weapon. |
| Travel destinations | Huayin is open from the start. Huazhou (30) and Chang'an (55) carry guidance for nearby content. Destination lookup takes a city ID and is independent of character level and job. |

The launch catalog contains native data rows. Add a row in `CharacterRules.cpp` to describe a future origin and its own weapon identifiers. The tests add a disabled synthetic row to a copy of the catalog, look up its pool and verify that it cannot create a character. The launch catalog remains China-only. Editing the catalog requires a C++ rebuild. The prototype identifiers support the model probe. The weapon and armor style decisions and combat trial are tracked in [#23](https://github.com/Maeximilion/roads-of-jade/issues/23).

## Reproduce the checks

Use the pinned Windows Unreal toolchain from the [zone probe guide](zone-network-probe.md#build-and-stage). From the repository root, set `$engine` and, if needed, `UE_SDKS_ROOT` as described there. The model tests run in a Development Editor build.

```powershell
$project = (Resolve-Path 'game/RoadsOfJade.uproject').Path
$build = Join-Path $engine 'Engine/Build/BatchFiles/Build.bat'
& $build RoadsOfJadeEditor Win64 Development "-Project=$project" -Compiler=VisualStudio2022 `
    -MaxParallelActions=12 -UBADisableRemote -NoXGE -NoFASTBuild -NoSNDBS
if ($LASTEXITCODE -ne 0) { throw 'Editor build failed' }

$editor = Join-Path $engine 'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
$report = Join-Path (Split-Path $project) "Saved/CharacterProbe/$([guid]::NewGuid())"
& $editor $project '-ExecCmds=Automation RunTests RoadsOfJade.Character' `
    '-TestExit=Automation Test Queue Empty' "-ReportExportPath=$report" `
    -unattended -NoP4 -NoSound -NullRHI -stdout -FullStdOutLogOutput
if ($LASTEXITCODE -ne 0) { throw 'Automation process failed' }

$results = Get-Content (Join-Path $report 'index.json') -Raw -ErrorAction Stop | ConvertFrom-Json
$expected = 'RoadsOfJade.Character.CityRecommendations', 'RoadsOfJade.Character.JobAndArmor', `
    'RoadsOfJade.Character.OriginWeaponPool'
if ($results.succeeded -ne $expected.Count -or
    (Compare-Object $expected @($results.tests.fullTestPath))) {
    throw 'Expected all three character tests to succeed'
}
$results.tests | Select-Object fullTestPath, state
```

`JobAndArmor` checks the level 29 and 30 boundary, all nine job and armor pairs on one bow user and the unchanged character fields after each switch. `OriginWeaponPool` checks China-only creation and the disabled data row. `CityRecommendations` checks that all three launch destinations resolve for a new character, including cities above that character's level.
