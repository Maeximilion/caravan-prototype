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

Only commit work with a documented origin and distribution rights. Use original names, code, art, models, audio and animations or components with a documented license. Record third-party origin, author, version, license, permitted distribution, attribution and evidence before import. Test data must be synthetic. Report security issues through the repository's private vulnerability reporting channel when enabled.

## Gate decisions

The owner can approve scope and evidence in a reviewed change. An issue closure, milestone date or passing status alone does not accept a gate. The setup exception covers GitHub and repository infrastructure. Product acceptance of G00, access to a reference PC and the later engine choice are tracked independently. See [the game brief](docs/game.md) and [the gate state](governance/gates.json).
