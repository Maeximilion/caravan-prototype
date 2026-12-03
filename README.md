# Roads of Jade

Roads of Jade is the working title of an independent PC MMORPG in early development. Public release naming is under review. Traders, Hunters and Thieves meet on the same roads as explorers and players hunting monsters. All characters start in Huayin. Huayin, Huazhou and Chang’an send and receive cargo on one main road in the planned China region. Longer routes let players avoid a risky stretch.

The owner accepted the scope of the closed multiplayer prototype on 2 December 2026. The technical spike is the active phase. [Planning decision](https://github.com/Maeximilion/roads-of-jade/issues/7) The first technical milestone will connect two clients to a server. Combat and persistent characters precede the first complete trade run.

- [Game brief and open-world jobs](docs/game.md)
- [Development sequence](docs/roadmap.md) and [maintainer project board](https://github.com/users/Maeximilion/projects/6)
- [Milestones](https://github.com/Maeximilion/roads-of-jade/milestones) and [work packages](https://github.com/Maeximilion/roads-of-jade/issues)
- [Working on the repository](CONTRIBUTING.md) and [current gate](governance/gates.json)
- [Asset and dependency provenance](docs/provenance/README.md)
- [Reporting a security issue](SECURITY.md)
- [Verified setup and outstanding access requirements](docs/setup-verification.md)
- [Windows engine and networking probe](docs/zone-network-probe.md)
- [Run a local dedicated server on Windows](docs/local-server-operation.md)
- [G02 client frame-time benchmark](docs/reference-scene-benchmark.md)

## Repository layout

| Location | Contents |
|---|---|
| `docs/` and `governance/` | Game brief, roadmap, development decisions, source approvals and gate policy. |
| `automation/` and `tests/` | Repository tooling and synthetic tests. |
| `game/Source/RoadsOfJade/` | Unreal C++ runtime module, currently containing the zone probe. |
| `game/Source/RoadsOfJadeServer/` | Planned server-only C++ module for authoritative game rules and persistence. |
| `game/Content/RoadsOfJade/Data/` | Planned gameplay data assets such as item definitions, ability costs and regional weather settings. |
| `game/Content/RoadsOfJade/` | Planned Unreal assets for characters, animations, maps, VFX and audio. |
| `art-source/` | Planned editable originals for approved models, textures and sound, with a record in [docs/provenance/](docs/provenance/README.md). |

The Windows client and dedicated server share the Unreal project under `game/`. Project assets and editable art originals enter their planned directories as their work packages open.
