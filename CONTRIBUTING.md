# Contributing

The repository is the source of truth for published work. The server and playtest are invite-only. Use an open package from the active gate and keep a pull request focused on its acceptance criteria.

## Update the checkout

For a first checkout on Windows, follow the [Windows toolchain guide](docs/setup-verification.md#windows-toolchain) and run its local checks.

From a clean canonical checkout run:

```sh
git fetch --prune origin
git switch main
git pull --ff-only origin main
git switch -c dev-codex/short-topic
```

For later sessions, `python automation/sync_main.py` fetches from origin, locates the checkout of main and fast-forwards it. It reports uncommitted changes or unpublished main commits so that they can be handled explicitly. On this project's canonical Windows clone the same command is available as `git sync-main`.

Commit the intended files and run the local checks. Push the topic branch with `git push -u origin HEAD`. Open the first PR against main. Branch dependent work from its prerequisite and target the preceding branch while the stack is open. Identify the prerequisite in the PR and include exactly one line `Closes #123` with the actual registered issue number.

The owner authorizes Codex to merge ready PRs on the owner's behalf when the required checks pass and review findings are resolved. Merge the lowest dependency first. After each merge, fetch and fast-forward the canonical main. Retarget the next PR to main, update its branch with the merged prerequisite, and verify the required checks for that head and base. Use the reviewed head SHA when merging. Resolve conflicts and repeat affected reviews and checks before proceeding. Preserve any diverged or dirty local branch for reconciliation.

For coordinated work, read the eligible issue IDs from `governance/gates.json` and their prerequisites from `governance/issues.json`. Give each worker an issue, a base revision, a defined write scope and a verifiable result. Keep dependent decisions with the coordinator. Report a changed interface or blocked dependency to affected workers before integrating their branches. Use a fresh code reviewer and verify the current-head checks before merging. The issue board reflects progress across these assignments.

## Local checks

With Python 3.11 or newer and Git, run `python -m unittest discover -s tests -p "test_*.py"`. To enable the staged-file check on each clone use `git config --local core.hooksPath .githooks`. Record the command, revision and outcome for each relevant check.

Use the [repository layout](README.md#repository-layout) for new files. Follow the [source approval and attribution procedure](docs/provenance/README.md) before importing assets or dependencies. Commit only synthetic test data. Keep local planning attachments, tester information, account exports and confidential license evidence outside the checkout. The root `private/` directory is also reserved for untracked local working files. Report security issues through the repository's private vulnerability reporting channel when enabled.

## Gate decisions

The owner can approve scope and evidence in a reviewed change. An issue closure, milestone date or passing status alone does not accept a gate. The owner accepted G00 on 2 December 2026 and deferred the weaker PC decision to release. G01 remains active for repository infrastructure. The later G02 decision covers validation of the chosen Unreal Engine 5 build. [Owner decision](https://github.com/Maeximilion/roads-of-jade/issues/7). See [the game brief](docs/game.md), the [gate state](governance/gates.json) and the [transition rules](docs/gates.md).
