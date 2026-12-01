"""Owner-dispatched stages. Only the current stage's credential is supplied by Actions."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys

from automation.review import OWNER, REPOSITORY, SHA, WORKFLOW, changed_paths, digest, read_policy, require, run_subject, validate_pr, verify_gate
from automation.review_adapters import PrivateLedger
from automation.review_attempt import infer, publish_attempt, reserve_attempt, settle_attempt, snapshot, validate_config
from automation.review_transport import IDENTITY_QUERY, github_transport, json_request, messages_transport


def dispatch_identity(env):
    require(env.get("GITHUB_EVENT_NAME") == "workflow_dispatch" and env.get("GITHUB_REPOSITORY") == REPOSITORY
            and env.get("GITHUB_WORKFLOW_REF") == f"{REPOSITORY}/.github/workflows/review-smoke.yml@refs/heads/main"
            and env.get("GITHUB_REF") == "refs/heads/main" and env.get("GITHUB_ACTOR") == OWNER
            and env.get("GITHUB_TRIGGERING_ACTOR") == OWNER and SHA.fullmatch(env.get("GITHUB_SHA", "")),
            "trusted owner dispatch on current main required")
    require(re.fullmatch(r"[1-9]\d*", env.get("PR_NUMBER", "")), "invalid PR number")
    return int(env["PR_NUMBER"])


def subject_from_github(number, base, read, config):
    pr = read(f"pulls/{number}")
    head = pr["head"]["sha"]
    validate_pr(pr, number, base, head)
    require(SHA.fullmatch(head) and read("git/ref/heads/main")["object"]["sha"] == base,
            "manual dispatch is stale")
    workflow = read("actions/workflows/pr-validation.yml")
    runs = read(f"actions/workflows/pr-validation.yml/runs?event=pull_request&head_sha={head}&per_page=100")
    require(0 < runs["total_count"] == len(runs["workflow_runs"]) <= 100,
            "validation run inventory incomplete")
    candidates = [r for r in runs["workflow_runs"] if any(p["number"] == number for p in r["pull_requests"])]
    require(candidates, "no associated validation run")
    newest = max(candidates, key=lambda r: r["id"])
    current = read(f"actions/runs/{int(newest['id'])}")
    event = {"action": "completed", "repository": {"full_name": REPOSITORY, "default_branch": "main"},
             "workflow_run": current}
    require(run_subject(event, workflow) == (number, base, head), "manual precheck is stale")
    jobs = read(f"actions/runs/{int(current['id'])}/attempts/{int(current['run_attempt'])}/jobs?per_page=100")
    require(jobs["total_count"] == len(jobs["jobs"]) <= 100, "validation job inventory incomplete")
    for name in ("policy-check", "automation-tests"):
        found = [j for j in jobs["jobs"] if j["name"] == name]
        require(len(found) == 1 and found[0]["status"] == "completed" and found[0]["conclusion"] == "success",
                "precheck skipped or failed")
    require(read(f"contents/{WORKFLOW}?ref={base}")["sha"] == read(f"contents/{WORKFLOW}?ref={head}")["sha"],
            "owner smoke requires the verified unmodified validation workflow")
    paths = changed_paths(number, pr["changed_files"], read)
    verify_gate(pr, paths, read_policy("gates.json"), read_policy("issues.json"), read)
    return pr, digest(config)


def validate_approval(record, packet, config, now):
    manifest = packet["manifest"]
    require(record["owner"] == OWNER and record["repository"] == REPOSITORY
            and record["pool"] == config["pool"] and record["config_digest"] == digest(config)
            and record["pr"] == packet["number"] and record["base"] == manifest["base"]
            and record["head"] == manifest["head"] and record["publisher_id"] == config["publisher_id"]
            and record["publisher_id"] != packet["author"], "private approval subject mismatch")
    require(all(record.get(key) is True for key in ("consumer_perimeter_verified", "provider_maximum_verified",
                                                     "auto_topup_disabled", "main_environment_verified",
                                                     "publisher_independence_verified", "utc_period_verified"))
            and type(record.get("maximum_monthly_usd")) is int and 0 < record["maximum_monthly_usd"] <= 50
            and record["maximum_monthly_usd"] == config["max_monthly_usd"], "missing provider or isolation evidence")
    for key in ("isolation_evidence", "bounded_account_evidence", "absolute_input_bound_evidence"):
        require(isinstance(config[key], str) and re.fullmatch(r"[a-f0-9]{64}", config[key])
                and record.get(key) == config[key], "actual evidence digests required")
    require(datetime.fromisoformat(record["valid_from"]) <= now < datetime.fromisoformat(record["valid_until"]),
            "private approval outside validity period")


class StageFiles:
    def __init__(self, path):
        self.path = path
        path.mkdir(mode=0o700, exist_ok=True)

    def put(self, name, value):
        # Exclusive writes make a repeated inference step fail before a second request.
        with (self.path / name).open("x", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, allow_nan=False)

    def get(self, name):
        return json.loads((self.path / name).read_text(encoding="utf-8"))


def execute(stage, *, files, config, clock, current=None, ledger=None, provider=None, publisher=None, read=None):
    validate_config(config)
    if stage == "prepare":
        files.put("packet", current())
        return
    packet = files.get("packet")
    identifier = packet["identifier"]
    if stage == "identity":
        response = publisher("POST", "graphql", IDENTITY_QUERY)
        require(not response.get("errors"), "independent GitHub identity unavailable")
        viewer = response["data"]["viewer"]
        require(viewer["id"] == config["publisher_id"] and viewer["id"] != packet["author"]
                and viewer["login"] and viewer["login"].casefold() != OWNER.casefold(),
                "independent publisher not authenticated")
        files.put("identity", viewer["id"])
        return
    if stage == "reserve":
        require(files.get("identity") == config["publisher_id"], "publisher identity missing")
        approval = ledger.approval()
        validate_approval(approval, packet, config, clock())
        files.put("approval", approval)
        files.put("held", reserve_attempt(config, packet, ledger, clock))
        return
    held = files.get("held")
    if stage == "refresh":
        require(current()["identifier"] == identifier, "review changed after reservation")
        files.put("refresh", clock().isoformat())
    elif stage == "infer":
        if not held["fresh"]:
            return
        now = clock()
        validate_approval(files.get("approval"), packet, config, now)
        age = now - datetime.fromisoformat(files.get("refresh"))
        require(timedelta(0) <= age <= timedelta(minutes=2), "fresh dispatch verification required")
        number, manifest = packet["number"], packet["manifest"]
        validate_pr(read(f"pulls/{number}"), number, manifest["base"], manifest["head"])
        require(read("git/ref/heads/main")["object"]["sha"] == manifest["base"], "base moved before dispatch")
        files.put("dispatch-started", identifier)
        files.put("response", infer(config, packet, held, provider, clock))
    elif stage == "settle":
        if held["fresh"]:
            ledger.save(identifier, files.get("response"))
        receipt = ledger.load(identifier)
        settle_attempt(config, identifier, receipt, ledger)
        files.put("settled", receipt)
    elif stage == "publish":
        receipt = files.get("settled")
        require(receipt["fingerprint"] == identifier, "settled receipt mismatch")
        publish_attempt(config, packet, receipt, publisher, lambda: current()["identifier"])
    else:
        raise ValueError("unknown stage")


def main(args):
    number = dispatch_identity(os.environ)
    config = read_policy("review-policy.json")
    require(len(args) == 1, "expected one controller stage")
    stage = args[0]
    if stage == "enabled":
        enabled = config["mode"] == "approved-inference"
        if enabled:
            validate_config(config)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
            out.write("enabled=" + str(enabled).lower() + "\n")
        print("Manual review is configured." if enabled else "Manual review is disabled. No secrets requested.")
        return
    validate_config(config)
    os.umask(0o077)
    run = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    require(re.fullmatch(r"\d+-\d+", run), "invalid execution identity")
    files = StageFiles(Path(os.environ["RUNNER_TEMP"]) / ("caravan-review-" + run))
    services = {}
    if stage in ("prepare", "refresh", "publish"):
        reader = github_transport(os.environ["METADATA_TOKEN"], role="reader", repository=REPOSITORY)
        def read(path):
            return reader("GET", f"repos/{REPOSITORY}/{path}", None)
        def current():
            return snapshot(config, lambda: subject_from_github(number, os.environ["GITHUB_SHA"], read, config), read)
        services["current"] = current
    if stage in ("identity", "publish"):
        services["publisher"] = github_transport(os.environ["PUBLISHER_TOKEN"], role="publisher", repository=REPOSITORY)
    if stage in ("reserve", "settle"):
        host = config["ledger_host"]
        transport = github_transport(os.environ["LEDGER_TOKEN"], role="ledger", repository=host)
        services["ledger"] = PrivateLedger(transport, host=host, pool=config["pool"])
    if stage == "infer":
        services["provider"] = messages_transport(os.environ["ANTHROPIC_API_KEY"])
        # The public prototype permits revision reads without passing a GitHub token to inference.
        def public_read(path):
            return json_request("api.github.com", "GET", f"/repos/{REPOSITORY}/{path}",
                                {"User-Agent": "caravan-review-controller"}, None)
        services["read"] = public_read
    execute(stage, files=files, config=config, clock=lambda: datetime.now(timezone.utc), **services)
    print(f"Completed review stage {stage}.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        sys.exit("Review stage stopped. Verify the trusted evidence and reservation; no automatic retry.")
