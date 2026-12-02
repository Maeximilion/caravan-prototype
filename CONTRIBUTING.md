# Contributing

The repository is the source of truth for published work. The server and playtest are invite-only. Use an open package from the active gate and keep a pull request focused on its acceptance criteria.

## Update the checkout

From a clean canonical checkout run:

```sh
git fetch --prune origin
git switch main
git pull --ff-only origin main
git switch -c dev-codex/short-topic
```

For later sessions, `python automation/sync_main.py` fetches from origin, locates the checkout of main and fast-forwards it. It reports uncommitted changes or unpublished main commits so that they can be handled explicitly. On this project's canonical Windows clone the same command is available as `git sync-main`.

Commit the intended files and run the local checks. Push the topic branch with `git push -u origin HEAD` and open a pull request targeting main. Include exactly one line `Closes #123` with the actual registered issue number. The maintainer verifies the current revision, reviews open findings and performs the final merge. After merge, repeat the fetch and fast-forward from the canonical checkout. Preserve any diverged or dirty local branch for reconciliation.

## Local checks

With Python 3.11 or newer and Git, run `python -m unittest discover -s tests -p "test_*.py"`. To enable the staged-file check on each clone use `git config --local core.hooksPath .githooks`. Record the command, revision and outcome for each relevant check.

Use the [repository layout](README.md#repository-layout) for new files. Follow the [source approval and attribution procedure](docs/provenance/README.md) before importing assets or dependencies. Commit only synthetic test data. Keep local planning attachments, tester information, account exports and confidential license evidence outside the checkout. The root `private/` directory is also reserved for untracked local working files. Report security issues through the repository's private vulnerability reporting channel when enabled.

## Gate decisions

The owner can approve scope and evidence in a reviewed change. An issue closure, milestone date or passing status alone does not accept a gate. The owner accepted G00 on 2 December 2026 and deferred the weaker PC decision to release. G01 remains active for repository infrastructure. The later G02 decision covers validation of the chosen Unreal Engine 5 build. [Owner decision](https://github.com/Maeximilion/caravan-prototype/issues/7). See [the game brief](docs/game.md) and [the gate state](governance/gates.json).
