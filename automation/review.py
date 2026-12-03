"""Read-only review preparation. It never requests inference or publishes a review."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "Maeximilion/roads-of-jade"
OWNER = REPOSITORY.split("/")[0]
OWNER_PILOT = "owner-pilot"
INFERENCE_MODES = (OWNER_PILOT, "approved-inference")
WORKFLOW = ".github/workflows/pr-validation.yml"
SHA = re.compile(r"[0-9a-f]{40}")


class AssociationError(ValueError):
    """Fixed diagnostic for a missing or conflicting PR association."""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def get_json(path, *, repository=REPOSITORY):
    # Endpoints are generated here. Never use an API URL supplied by PR metadata.
    endpoint = f"repos/{repository}" + (f"/{path}" if path else "")
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--method", "GET", endpoint],
        capture_output=True, timeout=30, check=False,
    )
    require(result.returncode == 0, "GitHub metadata unavailable")
    return json.loads(result.stdout)


def read_policy(name):
    return json.loads((ROOT / "governance" / name).read_text(encoding="utf-8"))


def verify_run(event, run, workflow):
    repo = event["repository"]
    require(repo["full_name"] == REPOSITORY and repo["default_branch"] == "main",
            "unexpected repository or default branch")
    require(event["action"] == "completed" and run["event"] == "pull_request"
            and run["status"] == "completed" and run["conclusion"] == "success",
            "ordinary PR validation did not complete successfully")
    require(run["repository"]["full_name"] == REPOSITORY
            and run["head_repository"]["full_name"] == REPOSITORY,
            "run belongs to another repository")
    require(workflow["path"] == WORKFLOW and workflow["state"] == "active"
            and run["workflow_id"] == workflow["id"] and run["path"] == WORKFLOW,
            "unexpected validation workflow")
    require(SHA.fullmatch(run["head_sha"]), "invalid validation head")


def reference_subject(pr, head):
    require(type(pr["number"]) is int and pr["number"] > 0, "invalid PR number")
    require(pr["head"]["sha"] == head, "validation head differs from its associated PR")
    require(SHA.fullmatch(pr["base"]["sha"]), "invalid validation base")
    return pr["number"], pr["base"]["sha"], head


def run_associations(run):
    rows = run.get("pull_requests")
    if not isinstance(rows, list) or len(rows) > 1:
        raise AssociationError("Validation run has invalid or ambiguous PR associations.")
    return rows


def run_subject(event, workflow):
    run = event["workflow_run"]
    verify_run(event, run, workflow)
    rows = run_associations(run)
    require(rows, "expected exactly one associated PR")
    return reference_subject(rows[0], run["head_sha"])


def verify_identity(pr, number):
    require(pr["number"] == number, "PR number mismatch")
    require(pr["base"]["repo"]["full_name"] == REPOSITORY
            and pr["head"]["repo"]["full_name"] == REPOSITORY
            and pr["base"]["ref"] == "main", "PR repository or base is ineligible")
    require(pr["user"]["login"] == OWNER and pr["user"]["type"] == "User",
            "bootstrap PR author is not the owner")


def validate_pr(pr, number, base, head):
    verify_identity(pr, number)
    require(pr["state"] == "open" and pr["draft"] is False, "PR is not open and ready")
    require(pr["base"]["sha"] == base and pr["head"]["sha"] == head,
            "PR revision changed")


def changed_paths(number, expected_count, fetch):
    require(type(expected_count) is int and 0 < expected_count <= 3000,
            "PR file count missing or exceeds GitHub's file-list limit")
    paths = set()
    destinations = set()
    for offset in range(0, expected_count, 100):
        page = fetch(f"pulls/{number}/files?per_page=100&page={offset // 100 + 1}")
        require(isinstance(page, list) and len(page) == min(100, expected_count - offset),
                "incomplete changed-files page")
        for item in page:
            path = item["filename"]
            require(isinstance(path, str) and path and path not in destinations,
                    "invalid or repeated changed path")
            destinations.add(path)
            paths.add(path)
            if item["status"] == "renamed":
                previous = item["previous_filename"]
                require(isinstance(previous, str) and previous, "missing rename source")
                paths.add(previous)
    return sorted(paths)


def verify_validation_jobs(run, fetch):
    run_id, attempt = run["id"], run["run_attempt"]
    jobs = fetch(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    require(jobs["total_count"] == len(jobs["jobs"]) <= 100, "validation job inventory incomplete")
    for name in ("policy-check", "automation-tests"):
        found = [job for job in jobs["jobs"] if job["name"] == name]
        require(len(found) == 1 and found[0]["status"] == "completed"
                and found[0]["conclusion"] == "success" and found[0]["head_sha"] == run["head_sha"],
                f"{name} missing, duplicated, skipped, failed or on another head")


def closed_subject(pr, number, head, branch):
    try:
        verify_identity(pr, number)
        subject = reference_subject(pr, head)
        require(pr["head"]["ref"] == branch, "PR head branch differs")
    except (ValueError, KeyError, TypeError):
        raise AssociationError("Commit-associated PR identity or revision could not be verified.") from None
    if pr.get("state") == "open":
        raise AssociationError("Commit-associated PR is still open.")
    if pr.get("state") != "closed":
        raise AssociationError("Commit-associated PR closure could not be verified.")
    return subject


def skip_closed_validation(wake, current, expected_subject, fetch):
    head = wake["head_sha"]
    branch = wake.get("head_branch")
    if not isinstance(branch, str) or not branch or current.get("head_branch") != branch:
        raise AssociationError("Validation head branch is missing or differs from the wakeup event.")
    verify_validation_jobs(current, fetch)
    try:
        rows = fetch(f"commits/{head}/pulls?per_page=100")
    except (ValueError, KeyError, OSError, subprocess.SubprocessError):
        raise AssociationError("GitHub commit-to-PR association is unavailable.") from None
    # A full first page is already ambiguous. A singleton on this page is complete.
    if not isinstance(rows, list):
        raise AssociationError("GitHub commit-to-PR lookup returned an invalid response.")
    if not rows:
        raise AssociationError("GitHub commit-to-PR lookup found no PR.")
    if len(rows) != 1:
        raise AssociationError("GitHub commit-to-PR lookup found multiple PRs.")
    candidate = rows[0]
    number = candidate.get("number") if isinstance(candidate, dict) else None
    if type(number) is not int or number <= 0:
        raise AssociationError("GitHub commit-to-PR lookup returned an invalid PR number.")
    subject = closed_subject(candidate, number, head, branch)
    if expected_subject is not None and subject != expected_subject:
        raise AssociationError("Commit-associated PR differs from the wakeup PR.")
    if closed_subject(fetch(f"pulls/{number}"), number, head, branch) != subject:
        raise AssociationError("Commit-associated PR revision changed during readback.")
    return {"pull_request": number, "head": head, "state": "skipped",
            "reason": "validated_pr_already_closed", "inference_calls": 0}


def prepare_run(event, trusted_sha, fetch, check_gate):
    workflow = fetch("actions/workflows/pr-validation.yml")
    wake = event["workflow_run"]
    verify_run(event, wake, workflow)
    require(type(wake["id"]) is int and wake["id"] > 0
            and type(wake["run_attempt"]) is int and wake["run_attempt"] > 0,
            "missing validation run identity")
    current = fetch(f"actions/runs/{wake['id']}")
    require(current["id"] == wake["id"] and type(current["run_attempt"]) is int
            and current["run_attempt"] == wake["run_attempt"], "validation run was superseded")
    verify_run(event, current, workflow)
    head = wake["head_sha"]
    if current["head_sha"] != head:
        raise AssociationError("Live validation head differs from the wakeup event.")
    wake_rows, live_rows = run_associations(wake), run_associations(current)
    wake_subject = reference_subject(wake_rows[0], head) if wake_rows else None
    if not live_rows:
        return skip_closed_validation(wake, current, wake_subject, fetch)
    if wake_subject is None or reference_subject(live_rows[0], head) != wake_subject:
        raise AssociationError("Live PR association differs from the wakeup event.")
    number, base, head = wake_subject
    skipped = {"pull_request": number, "head": head, "state": "skipped", "inference_calls": 0}
    pr = fetch(f"pulls/{number}")
    verify_identity(pr, number)
    if pr["state"] == "closed" or pr["draft"] is True:
        return skipped
    require(base == trusted_sha, "validation base is stale")
    validate_pr(pr, number, base, head)
    verify_validation_jobs(current, fetch)
    paths = changed_paths(number, pr["changed_files"], fetch)
    check_gate(pr, paths)
    latest = fetch(f"pulls/{number}")
    verify_identity(latest, number)
    if latest["state"] == "closed" or latest["draft"] is True:
        return skipped
    validate_pr(latest, number, base, head)
    require(latest["body"] == pr["body"] and latest["changed_files"] == pr["changed_files"],
            "PR metadata changed during preparation")
    require(fetch("git/ref/heads/main")["object"]["sha"] == trusted_sha,
            "default branch changed during preparation")
    return {"repository": REPOSITORY, "pull_request": number, "base": base, "head": head,
            "changed_files": pr["changed_files"], "path_digest": digest(paths),
            "state": "action_required", "inference_calls": 0}


def inspect_policy(policy):
    require(policy["mode"] in ("metadata-only", *INFERENCE_MODES), "unknown review mode")
    require(policy["max_monthly_usd"] == 50 and policy["paid_fallback"] is False
            and policy["auto_topup"] is False and policy["max_calls_per_attempt"] == 1
            and policy["tools"] == [] and policy["permitted_ref"] == "refs/heads/main"
            and policy["environment"] == "review-api", "review policy exceeds approved scope")
    if policy["mode"] in INFERENCE_MODES:
        from automation.review_attempt import validate_config
        validate_config(policy)
        if policy["mode"] == OWNER_PILOT:
            return "Owner pilot is configured. Automatic events only verify metadata."
        return "Automatic PR reviews are configured. This metadata check performs no inference."
    return "Paid reviews are paused. PR metadata validation remains available."


def verify_gate(pr, paths, policy, registry, fetch):
    from automation.gate import check_change, parse_json
    from automation.review_collect import pages, read_text, tree

    head_tree = None
    def read_candidate(path):
        nonlocal head_tree
        if head_tree is None:
            head_tree = tree(fetch, pr["head"]["sha"])
        return parse_json(read_text(fetch, head_tree[path], 128_000))

    def comments():
        return pages(fetch, f"issues/{pr['number']}/comments", key="id", expected=pr["comments"])

    return check_change(pr, paths, policy, registry, read_candidate, comments)


def main(argv):
    reason = inspect_policy(read_policy("review-policy.json"))
    if argv == ["status"]:
        print(f"action_required. {reason}")
        return 2
    require(argv == ["prepare"], "usage: python -m automation.review {status|prepare}")
    require(os.environ.get("GITHUB_EVENT_NAME") == "workflow_run"
            and os.environ.get("GITHUB_REF") == "refs/heads/main"
            and os.environ.get("GITHUB_REPOSITORY") == REPOSITORY,
            "trusted workflow_run on main required")
    def check_gate(pr, paths):
        verify_gate(pr, paths, read_policy("gates.json"), read_policy("issues.json"), get_json)

    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    report = prepare_run(event, os.environ["GITHUB_SHA"], get_json, check_gate)
    print(json.dumps(report, sort_keys=True))
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        if report.get("reason") == "validated_pr_already_closed":
            status = "Skipped delayed validation. The verified PR was already closed."
        else:
            status = "Skipped closed or draft PR." if report["state"] == "skipped" else reason
        summary.write(f"PR #{report['pull_request']}, head `{report['head']}`. {status} No inference occurred.\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except AssociationError as error:
        sys.exit(f"Review preparation stopped: {error}")
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        sys.exit("Review preparation stopped: metadata, gate or policy could not be verified.")
