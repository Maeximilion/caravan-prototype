# Review environment verification

The public repository bootstrap uses a disposable, non-production marker to test GitHub's deployment restrictions. The job checks only whether the marker is present. It does not print the value or contact a model provider.

| Git ref and trigger | Observed result |
| --- | --- |
| Branch `main`, manual dispatch | The marker-presence step [passed](https://github.com/Maeximilion/caravan-prototype/actions/runs/46765269725). |
| Tag `main`, tag push | GitHub [rejected the tag](https://github.com/Maeximilion/caravan-prototype/actions/runs/46765341691) before a runner executed a step. |
| Test branch, manual dispatch | GitHub [rejected the branch](https://github.com/Maeximilion/caravan-prototype/actions/runs/46765377848) before a runner executed a step. |
| Same-repository pull request | GitHub [rejected the PR merge ref](https://github.com/Maeximilion/caravan-prototype/actions/runs/46765599096) before a runner executed a step. |

The first three runs used revision `0414315cc1dd221215a91f2bbcc83a5cc2bbba15`. The pull request used head `639d2cd2adcfcd10a15d0a2445cf53e1e6529508`. The branch-only rule for `review-api` authorizes `main`. Product acceptance of G00 remains open. G01 currently authorizes repository setup.
