"""Authorize pull requests from policy and registry read from the trusted base."""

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


def linked_issue(body):
    matches = re.findall(r"^Closes #([1-9]\d*)[ \t]*\r?$", body or "", flags=re.MULTILINE | re.IGNORECASE)
    if len(matches) != 1:
        raise ValueError("Reference exactly one registered issue on a separate 'Closes #N' line.")
    return int(matches[0])


def validate(policy):
    state = policy["project_state"]
    active = policy["active_gate"]
    completed = policy["completed_gates"]
    suspended, target = policy["suspended_gate"], policy["resume_target"]
    if completed != list(GATES[:len(completed)]):
        raise ValueError("Completed gates must form an ordered prefix.")
    next_gate = GATES[len(completed)] if len(completed) < len(GATES) else None
    bootstrap = bool(policy.get("bootstrap_exception")) and not completed
    expected = "G01" if bootstrap else next_gate
    if state == "running":
        if active is None or active != expected or suspended or target:
            raise ValueError("Invalid running gate.")
    elif state == "paused":
        if active is not None or not expected or (suspended, target) not in ((expected, None), (None, expected)):
            raise ValueError("Invalid pause or resume target.")
    elif state == "completed":
        if active or suspended or target or policy.get("eligible_issues"):
            raise ValueError("Terminal state cannot authorize work.")
    else:
        raise ValueError("Unknown project state.")
    eligible = policy["eligible_issues"]
    if not isinstance(eligible, list) or len(eligible) != len(set(eligible)):
        raise ValueError("Invalid eligible issue list.")
    if any(not isinstance(key, str) or not re.fullmatch(rf"MMO-{active}-0[1-7]", key) for key in eligible):
        raise ValueError("Only active gate issues may be eligible.")


def authorize(policy, registry, *, issue_number, paths, owner_resume=False):
    validate(policy)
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
    return json.loads(subprocess.check_output(["git", "show", f"{ref}:{path}"]))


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


def check_pull_request(event):
    pr = event["pull_request"]
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    policy = read_at(base, "governance/gates.json")
    registry = read_at(base, "governance/issues.json")
    paths = subprocess.check_output(["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}"]).decode().split("\0")[:-1]
    proposal = read_at(head, "governance/gates.json")
    validate(proposal)
    if policy["project_state"] == "paused":
        authorized = owner_resume_authorized(pr, policy, proposal, owner_comments(pr))
        authorize(policy, registry, issue_number=None, paths=paths, owner_resume=authorized)
    else:
        authorize(policy, registry, issue_number=linked_issue(pr["body"]), paths=paths)
        if proposal != policy:
            if pr["user"]["login"] != pr["base"]["repo"]["owner"]["login"]:
                raise ValueError("An owner decision is required to change gate authority.")
            if not set(paths) <= RESUME_FILES or "governance/decision.json" not in paths:
                raise ValueError("Gate decisions require a separate evidenced governance change.")
            old, new = policy["completed_gates"], proposal["completed_gates"]
            import_g00 = (policy.get("bootstrap_exception") and old == [] and new == ["G00"]
                          and proposal["active_gate"] == "G01" and not proposal.get("bootstrap_exception"))
            if new not in (old, old + [policy["active_gate"]]) and not import_g00:
                raise ValueError("Gate history cannot skip stages.")
            if proposal["active_gate"] != policy["active_gate"] and proposal["project_state"] == "running":
                raise ValueError("Accept and activate in separate owner decisions.")
    return paths


if __name__ == "__main__":
    try:
        changed = check_pull_request(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()))
        print(f"Gate scope verified for {len(changed)} changed paths.")
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f"Gate check failed: {error}", file=sys.stderr)
        sys.exit(1)
