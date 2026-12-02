"""Authorize pull requests from policy and registry read from the trusted base."""

from datetime import date
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.request import Request, urlopen

GATES = tuple(f"G{number:02d}" for number in range(12))
RESUME_FILES = {"governance/gates.json", "governance/issues.json", "governance/decision.json"}
SETUP_FILES = {"README.md", "AGENTS.md", "CONTRIBUTING.md", "SECURITY.md", ".gitignore", ".gitattributes"}
SETUP_DIRS = {".github", ".githooks", "automation", "tests", "docs", "governance"}
GAME_EXTENSIONS = {".uasset", ".umap", ".uproject", ".cpp", ".h", ".fbx", ".wav", ".ogg"}
POLICY_FIELDS = {"schema_version", "project_state", "active_gate", "completed_gates", "suspended_gate",
                 "resume_target", "eligible_issues", "bootstrap_exception"}


def parse_json(data):
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate governance field: {key}")
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=unique_fields)


def linked_issue(body):
    matches = re.findall(r"^Closes #([1-9]\d*)[ \t]*\r?$", body or "", flags=re.MULTILINE | re.IGNORECASE)
    if len(matches) != 1:
        raise ValueError("Reference exactly one registered issue on a separate 'Closes #N' line.")
    return int(matches[0])


def validate(policy):
    if not isinstance(policy, dict) or set(policy) - POLICY_FIELDS:
        raise ValueError("Unexpected gate fields; use only active_gate to mark the active gate.")
    if "schema_version" in policy and (type(policy["schema_version"]) is not int or policy["schema_version"] != 1):
        raise ValueError("Unsupported gate policy version.")
    state = policy["project_state"]
    active = policy["active_gate"]
    completed = policy["completed_gates"]
    suspended, target = policy["suspended_gate"], policy["resume_target"]
    if not isinstance(completed, list) or completed != list(GATES[:len(completed)]):
        raise ValueError("Completed gates must form an ordered prefix.")
    next_gate = GATES[len(completed)] if len(completed) < len(GATES) else None
    bootstrap = policy.get("bootstrap_exception")
    if bootstrap is not None and (not isinstance(bootstrap, dict) or not bootstrap or completed):
        raise ValueError("The repository bootstrap is only valid before G00 acceptance.")
    expected = "G01" if bootstrap else next_gate
    if state == "running":
        if active is None or active != expected or suspended is not None or target is not None:
            raise ValueError("Invalid running gate.")
    elif state == "paused":
        if active is not None or not expected or (suspended, target) not in ((expected, None), (None, expected)):
            raise ValueError("Invalid pause or resume target.")
    elif state == "completed":
        if not completed or any(value is not None for value in (active, suspended, target)):
            raise ValueError("Terminal state cannot authorize work.")
    else:
        raise ValueError("Unknown project state.")
    eligible = policy["eligible_issues"]
    if not isinstance(eligible, list) or (state != "running" and eligible):
        raise ValueError("Invalid eligible issue list.")
    if state == "running" and not eligible:
        raise ValueError("A running gate must authorize at least one work package; suspend the gate to wait.")
    if any(not isinstance(key, str) or not re.fullmatch(rf"MMO-{active}-0[1-7]", key) for key in eligible):
        raise ValueError("Only active gate issues may be eligible.")
    if len(eligible) != len(set(eligible)):
        raise ValueError("Duplicate eligible issue.")


def validate_registry(policy, registry):
    ids, numbers = set(), set()
    for row in registry["issues"]:
        key, gate, number = row["id"], row["gate"], row["github_issue_number"]
        if gate not in GATES or not isinstance(key, str) or not re.fullmatch(rf"MMO-{gate}-0[1-7]", key):
            raise ValueError("Registered work packages must name exactly one matching gate.")
        if type(number) is not int or number < 1 or key in ids or number in numbers:
            raise ValueError("Duplicate or invalid registered work package.")
        if "github_labels" in row:
            labels = [label for label in row["github_labels"] if label.startswith("gate:")]
            if labels != [f"gate: {gate}"]:
                raise ValueError("The issue's gate label must match its registered gate.")
        ids.add(key)
        numbers.add(number)
    if not ids.issuperset(policy["eligible_issues"]):
        raise ValueError("Eligible work packages must exist in the issue registry.")


def authorize(policy, registry, *, issue_number, paths, owner_resume=False):
    validate(policy)
    validate_registry(policy, registry)
    if not paths:
        raise ValueError("No changed paths.")
    if policy["project_state"] == "paused" and owner_resume and set(paths) <= RESUME_FILES and "governance/gates.json" in paths:
        return
    if policy["project_state"] != "running":
        raise ValueError("No active gate permits this change.")
    matches = [issue for issue in registry["issues"] if issue["github_issue_number"] == issue_number]
    if len(matches) != 1 or matches[0]["id"] not in policy["eligible_issues"] or matches[0]["gate"] != policy["active_gate"]:
        raise ValueError("Issue is outside the currently authorized work.")
    if policy["active_gate"] == "G01":
        for name in paths:
            p = Path(name)
            if name not in SETUP_FILES and (len(p.parts) < 2 or p.parts[0] not in SETUP_DIRS):
                raise ValueError("G01 permits repository setup paths only.")
            if p.suffix.lower() in GAME_EXTENSIONS:
                raise ValueError("Game assets and implementation are outside repository setup.")


def read_at(ref, path):
    return parse_json(subprocess.check_output(["git", "show", f"{ref}:{path}"]))


def owner_resume_authorized(pr, policy, proposal, comments):
    """Only explicit owner instructions for this exact base, head and gate count."""
    target = policy["suspended_gate"] or policy["resume_target"]
    repo = pr["base"]["repo"]
    owner = repo["owner"]["login"]
    command = f"Activate {target} {pr['base']['sha']} {pr['head']['sha']}"
    return (
        policy["project_state"] == "paused"
        and target in GATES
        and pr["user"]["login"] == owner
        and (pr["head"].get("repo") or {}).get("full_name") == repo["full_name"]
        and proposal["active_gate"] == target
        and proposal["project_state"] == "running"
        and proposal["completed_gates"] == policy["completed_gates"]
        and proposal.get("bootstrap_exception") == policy.get("bootstrap_exception")
        and any(c["user"]["login"] == owner and c["body"].strip() == command for c in comments)
    )


def owner_comments(pr):
    repo = pr["base"]["repo"]["full_name"]
    number = int(pr["number"])
    url = f"https://api.github.com/repos/{repo}/issues/{number}/comments"
    page = 1
    while True:
        request = Request(f"{url}?per_page=100&page={page}", headers={"Accept": "application/vnd.github+json"})
        with urlopen(request, timeout=15) as response:
            batch = json.load(response)
        yield from batch
        if len(batch) < 100:
            return
        page += 1


def validate_running_change(policy, proposal, evidence, owner):
    """Validate an owner's recorded decision to change a running gate or its work packages."""
    old, new = policy["completed_gates"], proposal["completed_gates"]
    active = policy["active_gate"]
    import_g00 = (policy.get("bootstrap_exception") and old == [] and new == ["G00"]
                  and proposal["active_gate"] == "G01" and not proposal.get("bootstrap_exception"))
    decided_gate = "G00" if import_g00 else active
    if not isinstance(evidence, dict) or evidence.get("owner") != owner or evidence.get("gate") != decided_gate:
        raise ValueError("Gate decision must name its owner and the gate being decided.")
    if any(not isinstance(evidence.get(key), str) or not evidence[key].strip() for key in ("decision", "record", "date")):
        raise ValueError("Gate decision requires its date, decision and evidence reference.")
    date.fromisoformat(evidence["date"])
    decision = evidence["decision"]
    if import_g00:
        if decision not in ("accepted", "accepted_with_hardware_deferral"):
            raise ValueError("Importing G00 requires the owner's G00 acceptance.")
        return
    if policy.get("bootstrap_exception") != proposal.get("bootstrap_exception"):
        raise ValueError("The repository bootstrap cannot be introduced or changed.")
    if new == old:
        if decision == "package_authorized" and proposal["project_state"] == "running" and proposal["active_gate"] == active:
            return
        if decision == "paused" and proposal["project_state"] == "paused" and proposal["suspended_gate"] == active:
            return
        raise ValueError("An unfinished gate requires a package authorization or a decision to suspend it.")
    if decision != "accepted" or new != old + [active]:
        raise ValueError("Gate history requires an explicit acceptance of the active gate.")
    if proposal["project_state"] == "completed":
        return
    if proposal["project_state"] != "paused" or proposal["suspended_gate"] is not None:
        raise ValueError("Accept and activate in separate owner decisions.")


def check_change(pr, paths, policy, registry, read_candidate, comments):
    """Apply identical policy to local Git snapshots and hash-verified reviewer inputs."""
    proposal = read_candidate("governance/gates.json") if "governance/gates.json" in paths else policy
    validate(proposal)
    if policy["project_state"] == "paused":
        authorized = owner_resume_authorized(pr, policy, proposal, comments())
        authorize(policy, registry, issue_number=None, paths=paths, owner_resume=authorized)
    else:
        authorize(policy, registry, issue_number=linked_issue(pr["body"]), paths=paths)
        if proposal != policy:
            repo = pr["base"]["repo"]
            head_repo = pr["head"].get("repo") or {}
            if pr["user"]["login"] != repo["owner"]["login"] or head_repo.get("full_name") != repo["full_name"]:
                raise ValueError("An owner decision is required to change gate authority.")
            if not set(paths) <= RESUME_FILES or "governance/decision.json" not in paths:
                raise ValueError("Gate decisions require a separate evidenced governance change.")
            validate_running_change(policy, proposal, read_candidate("governance/decision.json"), repo["owner"]["login"])
    if proposal != policy or "governance/issues.json" in paths:
        candidate = read_candidate("governance/issues.json") if "governance/issues.json" in paths else registry
        validate_registry(proposal, candidate)
    return paths


def check_pull_request(event):
    pr = event["pull_request"]
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    policy = read_at(base, "governance/gates.json")
    registry = read_at(base, "governance/issues.json")
    paths = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}"]).decode().split("\0")[:-1]
    return check_change(pr, paths, policy, registry, lambda path: read_at(head, path), lambda: owner_comments(pr))


if __name__ == "__main__":
    try:
        changed = check_pull_request(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()))
        print(f"Gate scope verified for {len(changed)} changed paths.")
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f"Gate check failed: {error}", file=sys.stderr)
        sys.exit(1)
