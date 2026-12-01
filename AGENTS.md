# Repository workflow

Use this checkout as the Git source for the open-world MMORPG. Read CONTRIBUTING.md and governance/gates.json first. Keep local planning attachments and machine-specific information outside the public repository.

At the start of work, fetch origin with pruning. Fast-forward a clean local main from origin/main. Work on a focused branch, test changes, commit and push that branch. Fetch again before reporting its published state. After the owner merges, fast-forward the canonical local main. Preserve local changes and report divergence.

The owner authorized repository setup ahead of gameplay. The owner decides product acceptance, subsequent gates and the final merge. Game code starts only after its gate is active.
