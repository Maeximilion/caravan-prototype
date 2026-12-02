# Repository workflow

Use this checkout as the Git source for the open-world MMORPG. Read CONTRIBUTING.md and governance/gates.json first. Keep local planning attachments and machine-specific information outside the public repository.

At the start of work, fetch origin with pruning. Fast-forward a clean local main from origin/main. Work on a focused branch, test changes, commit and push that branch. Fetch again before reporting its published state. After each merge, fast-forward the canonical local main. Preserve local changes and report divergence.

The owner authorizes Codex to merge ready pull requests on the owner’s behalf when required checks pass and review findings are resolved. Stack dependent changes and merge in prerequisite order using the revision checks in CONTRIBUTING.md. The owner decides product acceptance and activation of subsequent gates. Game code starts only after its gate is active.
