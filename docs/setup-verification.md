# Repository setup evidence

This is the public infrastructure record for the owner-authorized repository bootstrap. The owner accepted G00 on 2 December 2026 and deferred the lower-spec hardware decision to release. G01 is active and G02 awaits a separate decision. [Acceptance record](https://github.com/Maeximilion/roads-of-jade/issues/7)

## Repository, project and branch

The default branch is `main`. Public issues, milestones and a separate maintainer project track work. The roadmap views share dates, with month and quarter zoom respectively. Date values require actual project evidence. The board contains 84 registered issues. The initial reconciliation repaired an intentionally cleared project field and a second run required zero writes. Use `python automation/project_sync.py` for a read-only comparison and add `--apply` to reconcile with a suitably authorized identity. [Issues](https://github.com/Maeximilion/roads-of-jade/issues) · [Milestones](https://github.com/Maeximilion/roads-of-jade/milestones) · [Maintainer board](https://github.com/users/Maeximilion/projects/6)

The Actions default token is read-only. Actions cannot approve pull requests. Action references must be pinned to commit SHAs. The [main ruleset](https://github.com/Maeximilion/roads-of-jade/rules/28523493) governs the branch. Required check names and the GitHub Actions app identify the producer at app level. They do not prove which workflow inside the repository emitted the name. The owner or authorized maintainer inspects the actual validation run, workflow path, base and head before merge. Publishing a required independent review depends on separate credentials and identity.

## Tests on GitHub

| Test | Result |
|---|---|
| Trusted dispatch from `main` | [A disposable marker was available](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765269725). |
| Tag named `main` | [GitHub denied deployment](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765341691). |
| Dispatch from a feature branch | [GitHub denied deployment](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765377848). |
| Same-repository pull request | [GitHub denied deployment for the merge ref](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765599096). |
| Locked issue and failing unit test | [Both checks rejected the controlled test change](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765598946). |
| Eligible issue with the same failing test | [Policy passed while the test failed](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765723628). |
| Corrected revision | [Both checks passed on `18d3998`](https://github.com/Maeximilion/roads-of-jade/actions/runs/46765936130). |
| Hosted board reconciliation before project credential entry | [The job stopped at its credential check](https://github.com/Maeximilion/roads-of-jade/actions/runs/46766642382). Built-in auto-add and the authenticated local reconciliation are available. |
| Hosted project write from main | [The workflow corrected one intentionally incorrect date](https://github.com/Maeximilion/roads-of-jade/actions/runs/46847673374). A direct read of the project confirmed the date was cleared. |
| Second hosted write | [The workflow checked the same 84 packages and found zero changes](https://github.com/Maeximilion/roads-of-jade/actions/runs/46847839306). |
| Real issue edit | [Editing #10 triggered reconciliation on main](https://github.com/Maeximilion/roads-of-jade/actions/runs/46848091814). A [second issue event](https://github.com/Maeximilion/roads-of-jade/actions/runs/46848405907) also completed with zero changes. |

On 2 December 2026 the registry matched 84 issues in 12 milestones, with five project views and 203 prerequisite references. Read prerequisites from the registry. GitHub's native blocking relationships were empty at this audit. The workflow schedules the same reconciliation for 04:17 UTC daily. The first timer-triggered run with the project credential was still pending at verification. [Issue and read-back record](https://github.com/Maeximilion/roads-of-jade/issues/10)

The branch-only deployment rule is scoped to the environment `review-api`. To repeat the marker test, use a fresh disposable value under `REVIEW_BOUNDARY_SENTINEL` and remove it after testing. All publicly visible diagnostics omit its value. Actual provider keys and privileged tokens belong only in the protected environment.

Review preparation, real provider prerequisites and the shared budget boundary are documented in [the review guide](review.md). No paid review has been verified. A green metadata or test run counts only for the check that produced it.
