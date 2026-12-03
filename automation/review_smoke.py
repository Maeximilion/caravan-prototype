"""Trusted PR review stages. Actions supplies the credentials for each stage separately."""

from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sys
import time

from automation.review import (
    INFERENCE_MODES, OWNER, OWNER_PILOT, REPOSITORY, SHA, WORKFLOW, changed_paths, digest, prepare_run,
    read_policy, require,
    run_subject, validate_pr, verify_gate, verify_validation_jobs,
)
from automation.review_adapters import PrivateLedger, verify_publication
from automation.review_collect import pages
from automation.review_attempt import (
    MAX_REVIEW_MICROUSD, IncompleteReview, infer, publication_evidence, publish_attempt, reserve_attempt, resolve_ledger_host,
    revision_eligible, settle_attempt, snapshot, standing_eligible, validate_config,
)
from automation.review_transport import (
    IDENTITY_QUERY, github_transport, messages_transport, validate_workspace_id, verify_model_access,
)


class InferPreDispatchError(ValueError):
    """A controlled stop in the current inference invocation, before the provider send path."""


def read_dispatch_metadata(read, path):
    try:
        return read(path)
    except (ValueError, OSError, HTTPException) as error:
        status = re.fullmatch(r"remote service returned HTTP ([1-5][0-9]{2})", str(error))
        label = "infer_pre_dispatch_github_metadata"
        if status:
            label += f" (HTTP {status[1]})"
        raise InferPreDispatchError(label) from error


def dispatch_identity(env):
    require(env.get("GITHUB_REPOSITORY") == REPOSITORY
            and env.get("GITHUB_WORKFLOW_REF") == f"{REPOSITORY}/.github/workflows/review-smoke.yml@refs/heads/main"
            and env.get("GITHUB_REF") == "refs/heads/main" and SHA.fullmatch(env.get("GITHUB_SHA", "")),
            "trusted review workflow on main required")
    event_name = env.get("GITHUB_EVENT_NAME")
    if event_name == "workflow_run":
        require(not env.get("PR_NUMBER"), "workflow run must select its PR from GitHub")
        return None
    require(event_name == "workflow_dispatch" and env.get("GITHUB_ACTOR") == OWNER
            and env.get("GITHUB_TRIGGERING_ACTOR") == OWNER, "trusted owner dispatch required")
    require(re.fullmatch(r"[1-9][0-9]*", env.get("PR_NUMBER", "")), "invalid PR number")
    return int(env["PR_NUMBER"])


def newest_validation(number, head, read):
    runs = read(f"actions/workflows/pr-validation.yml/runs?event=pull_request&head_sha={head}&per_page=100")
    require(0 < runs["total_count"] == len(runs["workflow_runs"]) <= 100,
            "validation run inventory incomplete")
    candidates = [r for r in runs["workflow_runs"] if any(p["number"] == number for p in r["pull_requests"])]
    require(candidates, "no associated validation run")
    require(all(type(r["id"]) is int and r["id"] > 0 for r in candidates), "invalid validation run IDs")
    return max(candidates, key=lambda r: r["id"])


def verify_validation_workflow(base, head, read):
    original = read(f"contents/{WORKFLOW}?ref={base}")["sha"]
    candidate = read(f"contents/{WORKFLOW}?ref={head}")["sha"]
    require(SHA.fullmatch(original) and candidate == original,
            "review requires the verified unmodified validation workflow")


def review_activity(number, head, read):
    comments = pages(read, f"issues/{number}/comments", key="id")
    marker = "<!-- codex-review-state:v1 "
    for comment in comments:
        if (comment["user"]["node_id"] != "BOT_kgDOC98s_g"
                or not (comment["body"] or "").startswith("<!-- codex-pull-request-review-summary -->")):
            continue
        for line in comment["body"].splitlines():
            if line.startswith(marker) and line.endswith(" -->"):
                state = json.loads(line[len(marker):-4])
                if any(isinstance(item, dict) and item.get("commit_sha") == head
                       and item.get("status") in ("queued", "pending", "running", "in_progress")
                       for item in state.values()):
                    return True
    checks = read(f"commits/{head}/check-runs?check_name=Graphify&filter=latest&per_page=100")
    return any(run["app"]["id"] == 4356270 and run["head_sha"] == head and run["status"] != "completed"
               for run in checks["check_runs"])


def wait_for_review_activity(number, head, read, *, clock=time.monotonic, sleep=time.sleep):
    # Give registered reviewers time to finish editing discussion before snapshotting it.
    # The full refresh and publication checks still detect later changes.
    deadline = clock() + 180
    previous_idle = False
    while clock() < deadline:
        try:
            active = review_activity(number, head, read)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, HTTPException):
            print("Reviewer progress unavailable. Proceeding with full revision and discussion checks.")
            return
        if previous_idle and not active:
            return
        previous_idle = not active
        sleep(min(15, max(0, deadline - clock())))
    print("Reviewer wait ended. Proceeding with full revision and discussion checks.")


def automatic_metadata(wakeup, base, read):
    gate = read_policy("gates.json")
    registry = read_policy("issues.json")
    verified_pr = None
    protected_changes = False

    def check_gate(pr, paths):
        nonlocal verified_pr, protected_changes
        verify_gate(pr, paths, gate, registry, read)
        verified_pr = pr
        protected_changes = any(
            path.startswith((".github/workflows/", ".githooks/", "governance/", "automation/review", "tests/test_review"))
            or path in ("automation/gate.py", "automation/source_check.py", "tests/test_gate.py", "tests/test_source_check.py")
            for path in paths
        )

    report = prepare_run(wakeup, base, read, check_gate)
    if report["state"] == "skipped":
        return report, None
    newest = newest_validation(report["pull_request"], report["head"], read)
    run = wakeup["workflow_run"]
    require((newest["id"], newest["run_attempt"]) == (run["id"], run["run_attempt"]),
            "newer validation superseded this workflow run")
    if protected_changes:
        report["reason"] = "protected_review_changes"
    else:
        verify_validation_workflow(base, report["head"], read)
    return report, verified_pr


def subject_from_github(number, base, read, config, *, wakeup=None, governance=None):
    if wakeup is not None:
        report, pr = automatic_metadata(wakeup, base, read)
        require(report["state"] == "action_required" and "reason" not in report and report["pull_request"] == number,
                "automatic review subject is no longer eligible")
        return pr, digest(config)

    pr = read(f"pulls/{number}")
    head = pr["head"]["sha"]
    validate_pr(pr, number, base, head)
    require(SHA.fullmatch(head) and read("git/ref/heads/main")["object"]["sha"] == base,
            "manual dispatch is stale")
    workflow = read("actions/workflows/pr-validation.yml")
    newest = newest_validation(number, head, read)
    current = read(f"actions/runs/{newest['id']}")
    require((current["id"], current["run_attempt"]) == (newest["id"], newest["run_attempt"]),
            "validation run was superseded")
    event = {"action": "completed", "repository": {"full_name": REPOSITORY, "default_branch": "main"},
             "workflow_run": current}
    require(run_subject(event, workflow) == (number, base, head), "manual precheck is stale")
    verify_validation_jobs(current, read)
    verify_validation_workflow(base, head, read)
    paths = changed_paths(number, pr["changed_files"], read)
    if governance is None:
        governance = {name: read_policy(name) for name in ("gates.json", "issues.json")}
    verify_gate(pr, paths, governance["gates.json"], governance["issues.json"], read)
    return pr, digest(config)


def validate_approval(record, packet, config, now):
    manifest = packet["manifest"]
    require(record["owner"] == OWNER and record["repository"] == REPOSITORY
            and record["pool"] == config["pool"] and record["config_digest"] == digest(config)
            and record["publisher_id"] == config["publisher_id"]
            and record["publisher_id"] != packet["author"], "private approval subject mismatch")
    if config["mode"] == OWNER_PILOT:
        require(record.get("scope") == "revision"
                and type(record.get("maximum_review_microusd")) is int
                and record["maximum_review_microusd"] == MAX_REVIEW_MICROUSD,
                "owner pilot requires an exact revision approval with the per-review limit")
    if record.get("scope") == "eligible-prs":
        require(not ({"pr", "base", "head"} & record.keys())
                and record.get("maximum_review_microusd") == MAX_REVIEW_MICROUSD,
                "ambiguous standing approval")
    else:
        require(record.get("scope", "revision") == "revision" and record["pr"] == packet["number"]
                and record["base"] == manifest["base"] and record["head"] == manifest["head"],
                "private approval subject mismatch")
    require(all(record.get(key) is True for key in ("consumer_perimeter_verified", "provider_maximum_verified",
                                                     "main_environment_verified",
                                                     "publisher_independence_verified", "utc_period_verified"))
            and (record.get("auto_topup_disabled") is True or record.get("no_payment_methods") is True)
            and type(record.get("maximum_monthly_usd")) is int and 0 < record["maximum_monthly_usd"] <= 50
            and record["maximum_monthly_usd"] == config["max_monthly_usd"], "missing provider or isolation evidence")
    for key in ("isolation_evidence", "bounded_account_evidence", "absolute_input_bound_evidence"):
        require(isinstance(config[key], str) and re.fullmatch(r"[a-f0-9]{64}", config[key])
                and record.get(key) == config[key], "actual evidence digests required")
    require(datetime.fromisoformat(record["valid_from"]) <= now < datetime.fromisoformat(record["valid_until"]),
            "private approval outside validity period")
    workspace_id = record.get("anthropic_workspace_id")
    if "anthropic_workspace_digest" in config:
        validate_workspace_id(workspace_id)
        require(digest(workspace_id) == config["anthropic_workspace_digest"], "private approval workspace mismatch")
    else:
        require("anthropic_workspace_id" not in record, "workspace is not pinned in the trusted policy")
    return workspace_id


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


def execute(stage, *, files, config, clock, current=None, ledger=None, provider_for=None, publisher=None, read=None,
            automatic=False):
    validate_config(config, automatic=automatic)
    workspace_digest = config.get("anthropic_workspace_digest")
    if stage == "prepare":
        files.put("packet", {**current(), "anthropic_workspace_digest": workspace_digest})
        return
    packet = files.get("packet")
    require(packet["anthropic_workspace_digest"] == workspace_digest, "workspace changed after preparation")
    identifier = packet["identifier"]
    if stage == "authorize":
        record = ledger.approval()
        if automatic and record.get("scope") != "eligible-prs":
            return False
        workspace_id = validate_approval(record, packet, config, clock())
        _, _, entries = ledger.snapshot()
        if not revision_eligible(entries, packet):
            return False
        if record.get("scope") == "eligible-prs" and not standing_eligible(entries, packet, digest(record)):
            return False
        files.put("provider-scope", {"workspace_id": workspace_id, "identifier": identifier})
        return True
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
        approval_head, approval = ledger.approval(with_head=True)
        require(not automatic or approval.get("scope") == "eligible-prs", "automatic review is not authorized")
        validate_approval(approval, packet, config, clock())
        files.put("approval", approval)
        grant = digest(approval) if approval.get("scope") == "eligible-prs" else None
        files.put("held", reserve_attempt(config, packet, ledger, clock, grant=grant, approval_head=approval_head))
        return
    held = files.get("held")
    if stage == "refresh":
        require(current()["identifier"] == identifier, "review changed after reservation")
        files.put("refresh", clock().isoformat())
    elif stage == "infer":
        if not held["fresh"]:
            return
        send_started = False

        def send(path, headers, body):
            nonlocal send_started
            send_started = True
            print("Sending the reserved provider request.", flush=True)
            try:
                response = provider(path, headers, body)
            except ValueError as error:
                if re.fullmatch(r"remote service returned HTTP [1-5][0-9]{2}", str(error)):
                    print(f"Provider request failed: {error}. Reservation retained.", flush=True)
                raise
            print("Provider returned a response. Verifying usage and review.", flush=True)
            return response

        try:
            now = clock()
            workspace_id = validate_approval(files.get("approval"), packet, config, now)
            age = now - datetime.fromisoformat(files.get("refresh"))
            require(timedelta(0) <= age <= timedelta(minutes=2), "fresh dispatch verification required")
            number, manifest = packet["number"], packet["manifest"]
            validate_pr(read_dispatch_metadata(read, f"pulls/{number}"), number, manifest["base"], manifest["head"])
            main_ref = read_dispatch_metadata(read, "git/ref/heads/main")
            require(main_ref["object"]["sha"] == manifest["base"], "base moved before dispatch")
            provider = provider_for(workspace_id)
            files.put("dispatch-started", identifier)
            response = infer(config, packet, held, send, clock)
        except InferPreDispatchError:
            raise
        except (KeyError, TypeError, ValueError) as error:
            if send_started:
                raise
            raise InferPreDispatchError("infer_pre_dispatch_validation") from error
        files.put("response", response)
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
        if files.get("approval").get("scope") == "eligible-prs":
            def read_published(path):
                return publisher("GET", f"repos/{REPOSITORY}/{path}", None)

            verify_publication(read_published, packet, receipt, config["publisher_id"],
                               evidence=publication_evidence(config, packet, receipt))
            files.put("published", identifier)
    elif stage == "record-pilot":
        approval = files.get("approval")
        if approval.get("scope") == "eligible-prs":
            require(files.get("published") == identifier, "publication proof missing")
            def confirm(entries):
                entry = entries[identifier]
                if entry.get("pilot_grant") != digest(approval):
                    return entries
                require(entry["actual"] is not None and entry.get("receipt") == files.get("settled"),
                        "pilot receipt or settlement missing")
                return {**entries, identifier: {**entry, "published": True}}
            ledger.change(confirm)
    else:
        raise ValueError("unknown stage")


def main(args):
    number = dispatch_identity(os.environ)
    automatic = number is None
    base = os.environ["GITHUB_SHA"]
    config = read_policy("review-policy.json")
    require(len(args) == 1, "expected one controller stage")
    stage = args[0]
    metadata_stage = stage in ("prepare", "refresh", "publish") or (automatic and stage == "enabled")
    if metadata_stage or stage == "infer":
        reader = None

        def read(path):
            nonlocal reader
            if reader is None:
                reader = github_transport(os.environ.get("METADATA_TOKEN"), role="reader", repository=REPOSITORY)
            return reader("GET", f"repos/{REPOSITORY}/{path}", None)

    if metadata_stage:
        wakeup = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")) if automatic else None

    if stage == "enabled":
        require(config["mode"] in ("metadata-only", *INFERENCE_MODES), "unknown review mode")
        eligible = True
        if automatic:
            report, _ = automatic_metadata(wakeup, base, read)
            number = report["pull_request"]
            eligible = report["state"] == "action_required" and "reason" not in report
            if report.get("reason") == "protected_review_changes":
                status = "Automatic review withheld for review infrastructure changes. Owner review required."
            elif report["state"] == "skipped":
                status = "Skipped closed or draft PR."
            else:
                status = "Validation and review metadata verified."
            print(json.dumps(report, sort_keys=True))
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
                summary.write(f"PR #{number}, head `{report['head']}`. {status}\n")
        enabled = eligible and config["mode"] in INFERENCE_MODES and not (automatic and config["mode"] == OWNER_PILOT)
        if enabled:
            validate_config(config, automatic=automatic)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
            out.write(f"enabled={str(enabled).lower()}\npr={number}\n")
        print("Protected review stages may proceed." if enabled else "Protected review stages skipped.")
        return
    validate_config(config, automatic=automatic)
    if automatic:
        value = os.environ.get("VALIDATED_PR_NUMBER", "")
        require(re.fullmatch(r"[1-9][0-9]*", value), "missing PR number from metadata job")
        number = int(value)
    os.umask(0o077)
    run = os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    require(re.fullmatch(r"\d+-\d+", run), "invalid execution identity")
    files = StageFiles(Path(os.environ["RUNNER_TEMP"]) / ("caravan-review-" + run))
    services = {}
    if stage == "provider-access":
        scope = files.get("provider-scope")
        require(scope["identifier"] == files.get("packet")["identifier"], "provider scope changed")
        if scope["workspace_id"] is not None:
            require(digest(scope["workspace_id"]) == config.get("anthropic_workspace_digest"), "workspace mismatch")
        verify_model_access(os.environ.get("ANTHROPIC_API_KEY"), scope["workspace_id"], config["approved_model"])
        files.put("provider-ready", scope["identifier"])
        print("Approved provider model verified without inference.")
        return
    if stage == "reserve":
        require(files.get("provider-ready") == files.get("packet")["identifier"], "provider access check required")
    if metadata_stage:
        if automatic and stage == "prepare":
            head = wakeup["workflow_run"]["head_sha"]
            require(SHA.fullmatch(head), "invalid wakeup head")
            wait_for_review_activity(number, head, read)

        def current():
            return snapshot(config, lambda: subject_from_github(number, base, read, config, wakeup=wakeup), read)
        services["current"] = current
    if stage in ("identity", "publish"):
        services["publisher"] = github_transport(os.environ["PUBLISHER_TOKEN"], role="publisher", repository=REPOSITORY)
    if stage in ("authorize", "reserve", "settle", "record-pilot"):
        host = resolve_ledger_host(config["ledger_host"], os.environ.get("REVIEW_LEDGER_HOST"))
        transport = github_transport(os.environ["LEDGER_TOKEN"], role="ledger", repository=host)
        services["ledger"] = PrivateLedger(transport, host=host, pool=config["pool"])
    if stage == "infer":
        def provider_for(workspace_id):
            return messages_transport(os.environ["ANTHROPIC_API_KEY"], workspace_id=workspace_id)
        services["provider_for"] = provider_for
        services["read"] = read
    result = execute(stage, files=files, config=config, clock=lambda: datetime.now(timezone.utc),
                     automatic=automatic, **services)
    if stage == "authorize":
        require(type(result) is bool, "missing ledger authorization decision")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as out:
            out.write(f"proceed={str(result).lower()}\n")
        if not automatic:
            require(result, "another review already claimed the pilot or revision")
        if not result:
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
                summary.write("Automatic review skipped. The pilot is pending or this revision has already been claimed.\n")
    print(f"Completed review stage {stage}.")


def cli(args):
    try:
        main(args)
    except InferPreDispatchError as error:
        sys.exit(f"{error}. This invocation stopped before the provider request. Reservation retained; no automatic retry.")
    except IncompleteReview as error:
        sys.exit(f"{error} Usage settled. No publication or automatic retry.")
    except Exception as error:
        if args == ["provider-access"]:
            reason = str(error)
            if reason not in ("provider credential unavailable or invalid", "approved model unavailable") and not re.fullmatch(
                    r"remote service returned HTTP [1-5][0-9]{2}", reason):
                reason = "check the protected workspace, model and provider connectivity"
            sys.exit(f"Provider access check failed before reservation: {reason}. No inference.")
        sys.exit("Review stage stopped. Verify the trusted evidence and reservation; no automatic retry.")


if __name__ == "__main__":
    cli(sys.argv[1:])
