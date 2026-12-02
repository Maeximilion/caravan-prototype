# Gate states

The [gate policy](../governance/gates.json) on main controls which work packages can enter the repository. Each package in the [issue registry](../governance/issues.json) belongs to one gate. The project board displays the resulting status. Closing an issue or reaching a milestone date does not change the active gate.

| State | Active gate | Permitted work |
|---|---|---|
| Running | The first unfinished gate | At least one listed package in that gate |
| Paused during a gate | None | An owner-authorized change to resume the suspended gate |
| Paused after acceptance | None | An owner-authorized change to activate the immediate successor |
| Completed | None | No further transitions |

Pause G04 before acceptance and the policy records `suspended_gate: G04`. When the owner accepts G08 and pauses, the completed history includes G08 and `resume_target` points to G09. In both cases the work list is empty until a separate activation. The owner can also end the project after accepting a gate. G11 has no successor.

Record a change to the running policy in `governance/decision.json` with the owner, gate, date and a reference to the decision. Use `package_authorized` to change eligible packages within the same gate, `paused` to suspend an unfinished gate, and `accepted` to accept a gate. Keep these decisions in a separate governance PR from the implementation they assess.

To resume, the owner identifies the target and the exact revisions in a comment on the governance PR using `Activate <gate> <base SHA> <head SHA>`. The guard and review preparation check the owner, revisions and allowed files. Refresh the authorization when either revision changes. A merge of a green implementation PR does not grant product acceptance or activate its successor.

G01 originally ran under a limited repository-setup exception. The [G00 owner decision](https://github.com/Maeximilion/roads-of-jade/issues/7) and [its import into main](https://github.com/Maeximilion/roads-of-jade/pull/87) document the transition to the regular sequence.
