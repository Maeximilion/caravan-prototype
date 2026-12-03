# Claude review preparation

The bootstrap controller can verify PR metadata. The unprivileged policy job records the reviewed subject before deciding whether to enter the protected review job. An authenticated closed or draft PR records `skipped`. The policy job alone does not attest to an external review.

## Run locally

```sh
python -B -m unittest discover -s tests -p "test_review*.py" -v
python -B -m automation.review status
```

The status command reports the trusted mode and exits 2 because it performs no review. Tests use synthetic inputs and make zero network requests.

## Verify an external review before merging

Run from a trusted checkout containing the checker. Use an existing GitHub CLI login with read access to the game repository and the approved private budget repository. Set the private repository name as owner/repository in the local environment when the trusted policy stores its digest.

~~~powershell
$env:REVIEW_LEDGER_HOST = 'owner/private-budget-repository'
python -B -m automation.review_verify 123
~~~

The command uses GitHub reads and prints one JSON record. Exit 0 and state `verified` require a complete receipt for the current review input, matching settled usage and exactly one matching app review with its inline comments and summary. Save the returned `head` for the later merge and supply it with `gh pr merge --match-head-commit`. GitHub still applies the current branch rules. If the merge is delayed or the PR changes, run the check again.

Exit 2 and state `action_required` mean the evidence could not be verified or the app reported findings. Use the reported review ID and finding locations for maintainer triage. The owner still needs to define what evidence can clear a reported finding on the same revision. The check currently requires a review with zero findings for exit 0. Changes to the title, description or reviewed discussion can also invalidate the fingerprint. If the revision was already claimed, take the evidence to the owner for a disposition.

## What runs on GitHub

Once installed on the default branch, a successful `PR validation` wakes the read-only controller. It checks out the trusted main revision, reads the registered workflow and run back from GitHub, checks the run attempt, open PR, same-repository owner, target branch, base and head. It reads the jobs for that attempt and requires exactly one completed, successful job on that head for each required name, **policy-check** and **automation-tests**. If an attempt lacks either job, rerun all validation jobs. It paginates changed filenames including rename sources, calls the shared gate policy and rereads the PR and main before reporting. A failed gate, truncated list, stale revision or unavailable API stops preparation. When the live validation run has lost its PR association, GitHub's commit lookup can only resolve a delayed run as `skipped`. Both validation jobs must have succeeded in the exact run attempt. The lookup must return exactly one closed PR that matches the validation head and branch, the owner and repository, any association from the wakeup event, and a separate PR readback. Missing, ambiguous or conflicting evidence stops preparation. The job executes no PR code or artifacts and loads no deployment environment or model credentials. An issue comment or bot reply cannot start this workflow. For a paused governance resume, the controller reads the proposed policy as a verified blob and checks the exact owner comment, gate, base, head and narrow path list using the same functions as the PR gate.

The result validator requires exact path coverage, valid diff anchors and complete findings. The request's `changed_lines` keys are the verified changed destinations, including renames and files without line changes. Each entry supplies inclusive ranges of absolute file line numbers. `LEFT` identifies deleted lines on the base, and `RIGHT` identifies added lines on the head. Reference files can inform the review. Coverage contains each `changed_lines` key exactly once. The request byte limit and fingerprint both include these ranges. The fingerprint also binds the repository, PR, base, head, policy, prompt and model. The model never chooses its fingerprint, spend or publication rights.

## Main branch evidence

On 2 December 2026, the active main ruleset listed exactly `policy-check` and `automation-tests`, both from the GitHub Actions app, with strict up-to-date checks. The ruleset dismisses stale approvals and requires resolved review threads. The required approval count is zero. Record the independent diff review and its exact head before merging. [Main ruleset](https://github.com/Maeximilion/roads-of-jade/rules/28523493)

- The gate check rejected a locked package and passed when the same revision was linked to an eligible package. The separate failing test still blocked validation. [Locked package](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765598946) · [Eligible package](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765723628)
- Review preparation for PR #93 recorded base `59d3aacf99d5deb55e2375da9247a8777eddc98c`, head `3dd25cdd5adb92f937dc674357c3ab48bbe7e674` and `action_required`. The earlier head had a separate validation result. [Earlier validation](https://github.com/Maeximilion/roads-of-jade/actions/runs/46850301079) · [Review preparation](https://github.com/Maeximilion/roads-of-jade/actions/runs/46850458934)
- PR #85 closed without merging even though an earlier validation passed on the same head. The close event skipped both jobs. [Closed PR](https://github.com/Maeximilion/roads-of-jade/pull/85) · [Earlier validation](https://github.com/Maeximilion/roads-of-jade/actions/runs/46767225848) · [Close event](https://github.com/Maeximilion/roads-of-jade/actions/runs/46767869594)

## What the integration fixtures exercise

`automation/review_attempt.py` connects the ordinary PR review stages using separate, injected transports. Its fixtures use a synthetic repository, a synthetic private ledger, a mock Messages response and a mock publisher. The standard-library HTTPS transports in `automation/review_transport.py` support GitHub read, private-ledger and COMMENT-publisher scopes and a fixed Anthropic Messages endpoint. Each accepts only its role's credential. Production stages require both the committed policy and the protected private approval. The private ledger can persist immutable model receipts using the same CAS and reject conflicting writes.

- The text collector verifies full Git trees and blob hashes on both revisions. It checks every changed path against the REST file inventory, reconstructs the changed lines and unchanged gaps from the exact patch, and loads the trusted explicit list of caller/contract paths. It paginates commit messages, reviews, inline discussions and issue comments. Missing data, unrelated merge bases, oversized payloads, unapproved paths, known secret patterns and unsupported binaries prevent a request. Changed binary assets need a separately verified provenance and human-review path before they can be supported.
- The trusted `reference_paths_by_change` policy maps exact changed paths to public repository files. A change to `docs/review.md` loads the review workflow, policy and the code that checks approval, reserves funds and scopes the credentials. A deletion or either side of a rename can activate the rule. The collector reads each selected path from both revisions where present and stops if it is absent from both. PR text and dispatch inputs cannot select references or authorize extra changed paths. References count toward the full manifest byte limit and fingerprint. Only actual changes require coverage or supply inline anchors. Changing the trusted policy also changes the approval digest.
- The private-ledger adapter reads one explicitly configured private host, tied to the pool. Its GraphQL commit uses the branch node ID and the exact expected head OID. A concurrent modification or unconfirmed write never grants a request. The mock provider receives one bounded Messages call. A timeout keeps the full reservation. A repeat with an authentic completed receipt can repair publication without buying a second inference. [GitHub commit API](https://docs.github.com/en/graphql/reference/commits#createcommitonbranch) · [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create)
- The publisher rechecks the full fingerprint and current PR before posting a COMMENT review with checked inline anchors. Only its configured independent identity can supply the matching review and one editable summary. A stale base or head stops publication. The fixture proves a duplicate produces zero additional comments.

## PR review workflow

The trusted policy is set to `owner-pilot`. Automatic events run the metadata job. Only the owner can dispatch a protected review on trusted `main` with a current private `scope: revision` approval for the exact PR number, base and head. The private approval must bind the current policy digest and a `maximum_review_microusd` of 2250000. The controller checks the approval before provider access and again for the ledger write. The conservative reservation must fit that limit.

The **PR review** workflow runs after successful PR validation for eligible same-repository PRs targeting `main`. Opening, reopening, marking ready, and pushing fixes each trigger validation. Mode `approved-inference` can also enable protected automatic reviews under a standing approval. Mode `metadata-only` skips the protected job for all events. The protected job binds the authenticated validation attempt to the exact PR base and head. A closed or draft PR is skipped. Forks cannot enter the protected review path. Review-infrastructure changes use owner dispatch. It checks the current validation, unchanged validation workflow, eligible issue and both revisions. Oversized, binary or excluded input stops before reservation.

The workflow checks its private authorization, verifies the pinned model through the read-only provider metadata endpoint and mints a short-lived GitHub App installation token for this repository. An empty key or failed model check stops before a reservation. Only the publisher can post a COMMENT review. The ledger writer is scoped to the private budget host. Its name is supplied as `REVIEW_LEDGER_HOST` and matched to its committed digest. The provider key is available only in the model check and inference steps. No PR code runs in the protected job.

The `automation-state` branch contains `review-budget.json` and the private `review-approval.json`. Both an exact approval (PR number, base and head) and the owner's standing `scope: eligible-prs` approval bind the repository, publisher identity, pool, policy digest, workspace, evidence and UTC validity period. The standing approval has a maximum of 2.25 USD per review and 50 USD per calendar month. Account evidence must confirm that auto-reload is disabled or that no payment method is available. The private evidence also covers provider and workspace limits, billing period, isolation and the model's total context.

The atomic budget write claims the repository, PR number, base and head. A different fingerprint for that revision cannot reserve again, including after an incomplete review. A repeat with the same fingerprint can finish publication from a previously saved complete receipt. A legacy reservation that identifies only the PR blocks a new fingerprint for that PR until its commits can be verified and recorded.

The first standing reservation also claims the standing pilot. Other revisions under that grant wait until the independent bot's review, inline findings and summary have been read back from GitHub and the provider receipt is settled. A known standard-price response with verified usage can settle even when the review is incomplete. An incomplete review cannot be published or unlock subsequent reviews. An unresolved provider charge retains the reservation. Inspect the ledger and provider record before any recovery. A clean review can have zero findings.

For a rejected review with verified usage, the private receipt records `incomplete_reason: invalid_review` and the fixed `invalid_review_reason` code. After settlement the workflow reports the same code. Codes are `invalid_json`, `protected_text`, `invalid_schema`, `incomplete`, `limitations`, `path_coverage`, `invalid_findings` and `invalid_anchor`. The receipt omits the response text and provider reasoning. Older `invalid_review` receipts retain their generic diagnostic. This diagnostic leaves revision deduplication in place.

## Optional Anthropic workspace pin

An organization-scoped Developer API key requires the `anthropic-workspace-id` request header. A key scoped to one workspace can omit it or send its own workspace ID. [Anthropic Developer API keys](https://platform.claude.com/docs/en/manage-claude/api-keys#select-a-workspace)

For an explicitly approved pin, provide the workspace ID as `anthropic_workspace_id` in the private `review-approval.json`. Set `anthropic_workspace_digest` in the trusted review policy to `automation.review.digest(workspace_id)`, the SHA-256 of the JSON string including its quotes. Include the pin when calculating the approval's `config_digest`. Keep the raw ID in the private approval. Omit both workspace fields to use the scope of a workspace-scoped key.

The smoke controller checks the private ID against the trusted digest before reserving and checks it again before inference. Changing the pin changes the review fingerprint and requires a fresh approval. The inference transport supplies the header from the validated ID. An approval mismatch or an extra request header stops the attempt before sending. The first billed request reached the approved workspace. GitHub has yet to receive a verified complete live review.

## Rotate or revoke review credentials

If a credential may have leaked, revoke it at its issuer immediately. Disable the **PR review** workflow and cancel pending and active review runs. A request dispatched before cancellation may still be billed. Reconcile it against the provider log and private ledger before releasing its reservation. For a planned rotation, pause dispatch and let active runs finish first.

Use the `review-api` environment on the default branch. The repository owner replaces each affected credential separately.

| Credential | Replacement and verification |
| --- | --- |
| `ANTHROPIC_API_KEY` | Create a Developer API key with access to the approved workspace. Enter it at the hidden terminal prompt below. Confirm the workspace, spend limit, active consumers and expiry in the provider console. The workflow verifies access to the approved model before reserving funds. |
| `REVIEW_LEDGER_TOKEN` | Issue a fine-grained GitHub token restricted to the private ledger repository, with Contents read/write and Metadata read. Replace the environment secret and check that the ledger retains its history, receipts and outstanding reservations. |
| `REVIEW_PUBLISHER_PRIVATE_KEY` | Generate a key pair for the existing GitHub App and replace the environment secret using the full PEM through a protected input. Confirm the app is installed only on the game repository with its approved permissions. The workflow verifies its publisher identity before reservation. |

For the provider key, run the command in an interactive terminal and paste the value when prompted. Keep the key out of command arguments, PR text and logs. [GitHub CLI secret input](https://cli.github.com/manual/gh_secret_set)

```sh
gh secret set ANTHROPIC_API_KEY --repo Maeximilion/roads-of-jade --env review-api
```

For planned rotation, retire the old credential at its issuer after installing the replacement. After suspected compromise, inspect issuer activity and revoke any exposed access tokens. Recheck the repositories and permissions granted to each replacement. Restore the workflow in the agreed mode. Refresh the private approval when the verified policy, workspace, cost perimeter or publisher changes. Record the date, scope, expiry and outstanding charges privately. A scheduled key change alone does not authorize an inference. [Anthropic Developer API keys](https://platform.claude.com/docs/en/manage-claude/api-keys) · [GitHub App key rotation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/managing-private-keys-for-github-apps)

## Shared budget

The monthly ceiling is **USD 50 across all consumers**. The offline ledger transitions use integer microdollars, round request bounds upward, reserve before dispatch, hold unknown usage, detect stale snapshots and settle an authenticated final amount at most once. Unresolved old-month reservations block rollover. A duplicate request returns the same state and grants no dispatch. The caller must commit a new reservation atomically against the old Git object SHA before making its single request. A process-local digest check alone cannot coordinate concurrent writers.

The cost function covers only standard input and output tokens. Any enabled surcharge, tool, caching tier or pricing uncertainty must block dispatch until included in the conservative maximum. A token count is an estimate. A safe upper bound must cover the entire actual request. Anthropic publicly lists `claude-sonnet-5-5`. The prepared configuration allows up to 14,000 output tokens including thinking. It reserves 1,050,000 input tokens, covering the full advertised 1M context. At standard prices the total bound is USD 2.24. [Model overview](https://platform.claude.com/docs/en/models/overview) · [Pricing](https://platform.claude.com/docs/en/about-claude/pricing) · [Token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting)

## Evidence required before live activation

1. Record the allowed account and spend perimeter, other consumers, maximum provider exposure, disabled auto-top-up, agreed billing period, approved versioned model/prices and maximum in/out tokens. Missing evidence keeps paid calls disabled.
2. Select one private ledger host for the shared pool. Bind the only authorized writer, persist reservations on `automation-state` by atomic compare-and-swap, then exercise actual conflict, settlement, duplicate, timeout and rollover behavior there. Historical entries and reservations survive failures.
3. Verify `review-api` isolation on the actual repository. Record the successful trusted-main dummy test and the refused PR, branch-dispatch and tag deployments. All privileged tokens need the correct isolated environment. The owner personally supplies the real API credential only after those checks.
4. Verify the separately credentialed deployment steps against the selected host, current provider account, independent publisher and actual rights. Bind trusted task-specific allowlisted context. The reservation must cover the model's entire verified context plus bounded output at the approved tariff. The smoke workflow serializes runs per PR and performs a full review for each new fingerprint. Binary provenance, a compatible incremental baseline, controlled paid retry, the final merge guard and live read-back still require separate evidence.
5. Within a committed reservation, run a small authorized real review and test an updated head, stale result and duplicate. Require an authentic complete review for the exact revision before enabling a required `claude-review` check. The owner or Codex acting under the standing merge authorization in [CONTRIBUTING.md](../CONTRIBUTING.md) merges the verified revision.
