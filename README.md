# Caravan Prototype

An independent PC MMORPG in early development. Traders, Hunters and Thieves meet on the same roads as explorers and players hunting monsters. In the planned China region, Huayin, Huazhou and Chang’an send and receive cargo on one main road. Longer routes let players avoid a risky stretch.

The owner accepted the scope of the closed multiplayer prototype on 2 December 2026. Repository setup is the active phase. [Planning decision](https://github.com/Maeximilion/caravan-prototype/issues/7) The first technical milestone will connect two clients to a server. Combat and persistent characters precede the first complete trade run.

- [Game brief and open-world jobs](docs/game.md)
- [Development sequence](docs/roadmap.md) and [maintainer project board](https://github.com/users/Maeximilion/projects/6)
- [Milestones](https://github.com/Maeximilion/caravan-prototype/milestones) and [work packages](https://github.com/Maeximilion/caravan-prototype/issues)
- [Working on the repository](CONTRIBUTING.md) and [current gate](governance/gates.json)
- [Asset and dependency provenance](docs/provenance/README.md)
- [Reporting a security issue](SECURITY.md)
- [Verified setup and outstanding access requirements](docs/setup-verification.md)

## Repository layout

| Location | Contents |
|---|---|
| `docs/` and `governance/` | Game brief, roadmap, development decisions, source approvals and gate policy. |
| `automation/` and `tests/` | Repository tooling and synthetic tests. |
| `game/Source/Caravan/` | Planned Unreal C++ module for the client and shared gameplay types. |
| `game/Source/CaravanServer/` | Planned server-only C++ module for authoritative game rules and persistence. |
| `game/Content/Caravan/Data/` | Planned gameplay data assets such as item definitions, ability costs and regional weather settings. |
| `game/Content/Caravan/` | Planned Unreal assets for characters, animations, maps, VFX and audio. |
| `art-source/` | Planned editable originals for approved models, textures and sound, with a record in [docs/provenance/](docs/provenance/README.md). |

Game and art directories will be created with their first authorized files. They share one Unreal project so clients and the dedicated server can build against the same gameplay types.
