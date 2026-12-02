# Asset and dependency provenance

Keep a public Markdown record here for each original game asset or related set of assets. Use a short descriptive filename. Record the repository paths of the editable source and the exported assets, the creator or project credit, the creation method, any external inputs, and where the result may be distributed. A model and its animations may share a record when their origin and permitted use match. For ordinary original source code, the Git history and the contribution record identify its origin.

## External material

Before importing third-party code, models, textures, samples or fonts, add a proposed entry to [the source register](../../governance/source-policy.json) in a reviewable change. Each entry in `approved_external_sources` identifies the following:

- The component, creator and canonical source URL.
- The exact version or SHA-256 and the paths the approval covers.
- The license or permission, a public evidence reference, and any required credit or notices.
- Whether the material may appear in this public repository, in the test client or server build, or in a later distribution. State the permitted use for each intended destination.

The owner reviews the entry before import. An empty register means no external game material has been approved. A license allowing a compiled game to ship an asset can still restrict publication of its editable source. Keep private receipts and permission correspondence outside Git. If public source redistribution is unclear, hold the files pending clarification.

## Example record

This fictional entry shows the minimum information for a project original. The paths are illustrative.

| Field | Example |
|---|---|
| Asset and credit | Wooden cargo case, Example Artist |
| Editable source and export | `art-source/props/cargo-case.blend`, `game/Content/RoadsOfJade/Props/SM_CargoCase.uasset` |
| Method and inputs | Modeled from primitives, materials created for the example, no external inputs. |
| Distribution decision | Internal prototype review only. Public source and release distribution pending owner approval. |

Use synthetic identities and values in public examples and fixtures. Ripped game assets, leaked code, private player data and machine credentials are excluded from the repository.
