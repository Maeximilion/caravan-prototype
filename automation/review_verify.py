"""Verify an existing external review for a maintainer using GitHub reads only."""

import argparse
from datetime import datetime, timedelta
import json
import os
import re
import subprocess
import sys

from automation.review import SHA, digest, get_json, require, validate_pr
from automation.review_adapters import BRANCH, LEDGER, PrivateLedger, verify_publication
from automation.review_attempt import (
    attempt_maximum, publication_evidence, require_publishable, resolve_ledger_host,
    revision_eligible, revision_identity, snapshot, usage_cost,
)
from automation.review_collect import read_text, tree
from automation.review_result import checked_result, unique_fields
from automation.review_smoke import subject_from_github


def verify_receipt(config, packet, entries):
    identifier = packet["identifier"]
    entry = entries.get(identifier)
    require(entry is not None, "no private reservation for the current review fingerprint")
    subject, revision = revision_identity(packet)
    other_entries = {key: value for key, value in entries.items() if key != identifier}
    require(entry.get("subject") == subject and digest(entry.get("revision")) == digest(revision)
            and revision_eligible(other_entries, packet), "budget reservation does not uniquely bind this revision")
    receipt = entry.get("receipt")
    require(isinstance(receipt, dict), "private review receipt missing")
    require_publishable(receipt)
    require(receipt.keys() == {"fingerprint", "model", "month", "at", "usage", "output"}
            and receipt["fingerprint"] == identifier and receipt["model"] == config["approved_model"]
            and receipt["month"] == entry["month"], "private receipt identity or billing month differs")
    try:
        at = datetime.fromisoformat(receipt["at"])
    except (ValueError, TypeError):
        raise ValueError("invalid receipt timestamp") from None
    require(at.utcoffset() == timedelta(0) and at.strftime("%Y-%m") == entry["month"],
            "receipt timestamp does not match the UTC billing month")
    usage = receipt["usage"]
    require(isinstance(usage, dict) and usage.keys() == {"response_id", "model", "input_tokens", "output_tokens"}
            and usage["model"] == config["approved_model"]
            and isinstance(usage["response_id"], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", usage["response_id"]),
            "provider usage identity is invalid")
    require(entry["price_version"] == config["approved_price_version"]
            and entry["maximum"] == attempt_maximum(config)
            and entry["actual"] == usage_cost(config, usage), "review charge is unsettled or differs from verified usage")
    checked_result(receipt["output"], packet["lines"])
    return receipt


def verify_current_review(number, base, governance, *, read, ledger):
    config = governance["review-policy.json"]

    def current():
        return snapshot(config, lambda: subject_from_github(number, base, read, config, governance=governance), read)

    packet = current()
    _, _, entries = ledger.snapshot()
    receipt = verify_receipt(config, packet, entries)

    identifier, head = packet["identifier"], packet["manifest"]["head"]
    evidence = publication_evidence(config, packet, receipt)
    review_id = verify_publication(read, packet, receipt, config["publisher_id"], evidence=evidence)
    _, _, refreshed_entries = ledger.snapshot()
    require(verify_receipt(config, packet, refreshed_entries) == receipt, "private receipt changed during verification")
    require(current()["identifier"] == identifier, "review revision or context changed during verification")
    require(verify_publication(read, packet, receipt, config["publisher_id"], evidence=evidence) == review_id,
            "published review changed during verification")
    latest_pr = read(f"pulls/{number}")
    validate_pr(latest_pr, number, base, head)
    require(all(latest_pr[key] == packet["manifest"][key] for key in ("title", "body")),
            "PR description changed during verification")
    require(read("git/ref/heads/main")["object"]["sha"] == base, "main moved during verification")

    result = {"pull_request": number, "review_id": review_id}
    findings = receipt["output"]["findings"]
    if findings:
        return {**result, "state": "action_required", "reason": "external_review_findings",
                "findings": [{key: finding[key] for key in ("severity", "path", "line", "side")} for finding in findings]}
    return {**result, "state": "verified", "base": base, "head": head, "fingerprint": identifier}


def trusted_governance(base, read):
    files = tree(read, base)
    return {name: json.loads(read_text(read, files[f"governance/{name}"], 524_288), object_pairs_hook=unique_fields)
            for name in ("gates.json", "issues.json", "review-policy.json")}


def ledger_reader(host, read):
    root = f"repos/{host}"
    ref = f"git/ref/heads/{BRANCH}"
    contents = f"contents/{re.escape(LEDGER)}\\?ref={SHA.pattern}"

    def request(method, path, body):
        require(method == "GET" and body is None, "private ledger transport is read-only")
        if path == root:
            return read("", repository=host)
        require(path.startswith(root + "/"), "unexpected private ledger repository")
        endpoint = path.removeprefix(root + "/")
        require(endpoint == ref or re.fullmatch(contents, endpoint), "unexpected private ledger endpoint")
        return read(endpoint, repository=host)

    return request


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pr", type=int, help="open PR number targeting main")
    args = parser.parse_args(argv)
    if args.pr <= 0:
        parser.error("PR number must be positive")
    try:
        base = get_json("git/ref/heads/main")["object"]["sha"]
        require(SHA.fullmatch(base), "invalid current main revision")
        governance = trusted_governance(base, get_json)
        config = governance["review-policy.json"]
        host = resolve_ledger_host(config["ledger_host"], os.environ.get("REVIEW_LEDGER_HOST"))
        ledger = PrivateLedger(ledger_reader(host, get_json), host=host, pool=config["pool"])
        result = verify_current_review(args.pr, base, governance, read=get_json, ledger=ledger)
    except ValueError as error:
        result = {"state": "action_required", "reason": str(error)}
    except (KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError):
        result = {"state": "action_required", "reason": "trusted GitHub or private ledger evidence unavailable"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["state"] == "verified" else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
