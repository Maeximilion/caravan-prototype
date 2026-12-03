"""Shared stages for the trusted manual review and deterministic integration tests."""

from datetime import datetime, timezone
import re

from automation.review import INFERENCE_MODES, OWNER_PILOT, REPOSITORY, SHA, digest, require
from automation.review_adapters import PROMPT, ask_messages, publish
from automation.review_budget import integer, maximum_cost, reserve, settle
from automation.review_collect import collect
from automation.review_result import LimitationCode, RejectionReason, fingerprint


MAX_REVIEW_MICROUSD = 2_250_000


class IncompleteReview(ValueError):
    """A verified charge whose review cannot be published."""


def require_publishable(receipt):
    if "incomplete_reason" in receipt:
        reason = receipt["incomplete_reason"]
        require(reason in ("max_tokens", "refusal", "invalid_review"), "unknown incomplete receipt")
        if "invalid_review_reason" in receipt:
            detail = receipt["invalid_review_reason"]
            require(reason == "invalid_review" and detail in tuple(RejectionReason), "unknown review rejection reason")
            reason = f"{reason}/{detail}"
        if "limitation_codes" in receipt:
            codes = receipt["limitation_codes"]
            require(reason == "invalid_review/limitations" and isinstance(codes, list)
                    and 0 < len(codes) <= len(LimitationCode) and all(code in tuple(LimitationCode) for code in codes),
                    "invalid limitation codes")
            reason += "/" + ",".join(codes)
        raise IncompleteReview(f"Review incomplete ({reason}).")
    require(isinstance(receipt.get("output"), dict), "review output missing")


def resolve_ledger_host(binding, supplied):
    if binding.startswith("sha256:"):
        require(isinstance(supplied, str) and binding == "sha256:" + digest(supplied),
                "private budget host differs from its trusted binding")
        return supplied
    return binding


def attempt_maximum(config):
    return maximum_cost(config["input_token_bound"], config["output_token_limit"],
                        config["input_price_per_million_microusd"], config["output_price_per_million_microusd"])


def validate_config(config, *, automatic=False):
    mode = config.get("mode")
    require(mode in INFERENCE_MODES
            and all(config.get(k) for k in ("approved_model", "pool", "ledger_host", "publisher_id",
                                            "approved_price_version", "approved_paths",
                                            "bounded_account_evidence", "isolation_evidence",
                                            "absolute_input_bound_evidence")),
            "live inputs and evidence are unavailable")
    require(config["max_calls_per_attempt"] == 1 and config["tools"] == []
            and config["max_monthly_usd"] == 50 and config["paid_fallback"] is False
            and config["auto_topup"] is False and config["environment"] == "review-api"
            and config["permitted_ref"] == "refs/heads/main", "unsafe review configuration")
    if "anthropic_workspace_digest" in config:
        workspace_digest = config["anthropic_workspace_digest"]
        require(isinstance(workspace_digest, str) and re.fullmatch(r"[a-f0-9]{64}", workspace_digest),
                "invalid approved workspace digest")
    require(type(config.get("verified_model_context_tokens")) is int
            and 0 < config["verified_model_context_tokens"] <= config["input_token_bound"],
            "the model's complete context is not covered by the reservation")
    if mode == OWNER_PILOT:
        require(not automatic, "owner pilot requires an owner dispatch")
        require(attempt_maximum(config) <= MAX_REVIEW_MICROUSD, "per-review authorization exceeded")


def snapshot(config, subject, read):
    validate_config(config)
    pr, trusted_config_digest = subject()
    require(trusted_config_digest == digest(config), "trusted configuration changed")
    require(pr["user"]["node_id"] and pr["user"]["node_id"] != config["publisher_id"],
            "independent publisher required before reservation")
    manifest, lines = collect(pr, read, approved_paths=config["approved_paths"],
                              max_bytes=config["max_bytes"], publisher_id=config["publisher_id"],
                              include_changed_text=config.get("include_changed_text") is True,
                              reference_paths_by_change=config.get("reference_paths_by_change"))
    identifier = fingerprint(repository=REPOSITORY, number=pr["number"], base=manifest["base"],
                             head=manifest["head"], policy=trusted_config_digest,
                             prompt=digest(PROMPT), manifest=digest(manifest), model=config["approved_model"])
    return {"number": pr["number"], "author": pr["user"]["node_id"], "manifest": manifest,
            "lines": lines, "identifier": identifier}


def revision_identity(packet):
    manifest = packet["manifest"]
    number, base, head = packet["number"], manifest["base"], manifest["head"]
    require(type(number) is int and number > 0 and SHA.fullmatch(base) and SHA.fullmatch(head),
            "invalid review revision")
    return f"{REPOSITORY}#{number}", [number, base, head]


def revision_eligible(entries, packet):
    if packet["identifier"] in entries:
        return True
    subject, revision = revision_identity(packet)
    for entry in entries.values():
        stored_subject, stored_revision = entry.get("subject"), entry.get("revision")
        if stored_subject in (None, subject) and stored_revision == revision:
            return False
        if stored_subject == subject:
            # Older exact approvals recorded the PR without its commits.
            if not (isinstance(stored_revision, list) and len(stored_revision) == 3
                    and stored_revision[0] == revision[0]
                    and all(isinstance(sha, str) and SHA.fullmatch(sha) for sha in stored_revision[1:])):
                return False
    return True


def standing_eligible(entries, packet, grant):
    pilots = [(key, entry) for key, entry in entries.items() if entry.get("pilot_grant") == grant]
    require(len(pilots) <= 1, "conflicting pilot records")
    if not pilots:
        return True
    key, pilot = pilots[0]
    return key == packet["identifier"] or (
        pilot.get("published") is True and pilot["actual"] is not None
        and (pilot.get("receipt") or {}).get("fingerprint") == key)


def reserve_attempt(config, packet, private_ledger, clock, *, grant=None, approval_head=None):
    require(private_ledger.pool == config["pool"] and
            private_ledger.host == resolve_ledger_host(config["ledger_host"], private_ledger.host),
            "wrong approved ledger")
    identifier = packet["identifier"]
    now = clock()
    require(isinstance(now, datetime) and now.utcoffset() == timezone.utc.utcoffset(now), "UTC clock required")
    month = now.strftime("%Y-%m")
    amount = attempt_maximum(config)
    owner_pilot = config["mode"] == OWNER_PILOT
    if owner_pilot:
        require(approval_head and grant is None, "a current exact owner approval is required")
    if grant is not None or owner_pilot:
        require(amount <= MAX_REVIEW_MICROUSD, "per-review authorization exceeded")
    subject_name, revision = revision_identity(packet)

    def hold(entries):
        require(revision_eligible(entries, packet), "review revision already claimed or legacy reservation unresolved")
        if grant is not None:
            require(standing_eligible(entries, packet, grant), "pilot already claimed")
        require(not any(key != identifier and e["actual"] is None and e.get("subject") == subject_name
                        for key, e in entries.items()), "another inference may still be active for this PR")
        updated = reserve(entries, identifier, expected_digest=digest(entries), month=month,
                          maximum=amount, price_version=config["approved_price_version"], cap_usd=config["max_monthly_usd"])
        if updated is not entries:
            updated[identifier]["subject"] = subject_name
            updated[identifier]["revision"] = revision
            if grant is not None and not any(e.get("pilot_grant") == grant for e in entries.values()):
                updated[identifier]["pilot_grant"] = grant
        return updated

    return {"fresh": private_ledger.change(hold, expected_head=approval_head, standing_grant=grant), "month": month,
            "identifier": identifier}


def infer(config, packet, reservation, inference, clock):
    month = reservation["month"]
    require(reservation["fresh"] is True and reservation["identifier"] == packet["identifier"]
            and clock().strftime("%Y-%m") == month, "fresh reservation required for this attempt")
    result = ask_messages(inference, config["approved_model"], config["input_token_bound"],
                          config["output_token_limit"], packet["manifest"], packet["lines"])
    completed_at = clock()
    require(completed_at.strftime("%Y-%m") == month, "provider billing month needs reconciliation")
    return {**result, "fingerprint": packet["identifier"], "month": month,
            "at": completed_at.isoformat(), "model": config["approved_model"]}


def usage_cost(config, usage):
    input_tokens = integer(usage["input_tokens"], minimum=0)
    output_tokens = integer(usage["output_tokens"], minimum=0)
    require(input_tokens <= config["input_token_bound"] and output_tokens <= config["output_token_limit"],
            "usage exceeds bounds")
    return (input_tokens * config["input_price_per_million_microusd"]
            + output_tokens * config["output_price_per_million_microusd"] + 999_999) // 1_000_000


def settle_attempt(config, identifier, receipt, ledger):
    require(receipt and receipt["fingerprint"] == identifier and receipt["model"] == config["approved_model"],
            "reservation is unresolved; never repeat inference")
    costs = usage_cost(config, receipt["usage"])
    ledger.change(lambda entries: settle(entries, identifier, expected_digest=digest(entries),
                                          provider_month=receipt["month"], actual=costs))
    require_publishable(receipt)


def publication_evidence(config, packet, receipt):
    manifest, identifier = packet["manifest"], packet["identifier"]
    return {"fingerprint": identifier, "base": manifest["base"], "head": manifest["head"],
            "repository": REPOSITORY, "pr": packet["number"], "scope": "full", "previous_review": None,
            "policy": digest(config), "prompt": digest(PROMPT), "manifest": digest(manifest),
            "requested_model": config["approved_model"], "usage": receipt["usage"],
            "reservation": identifier, "at": receipt["at"]}


def publish_attempt(config, packet, receipt, publisher, still_current):
    require_publishable(receipt)
    manifest, identifier = packet["manifest"], packet["identifier"]
    publish(publisher, number=packet["number"], base=manifest["base"], head=manifest["head"],
            fingerprint=identifier, author_id=packet["author"], publisher_id=config["publisher_id"],
            output=receipt["output"], allowed_lines=packet["lines"],
            evidence=publication_evidence(config, packet, receipt), still_current=still_current)


def run_attempt(config, *, subject, read, private_ledger, inference, publisher, receipts, clock):
    def current():
        return snapshot(config, subject, read)["identifier"]
    packet = snapshot(config, subject, read)
    identifier = packet["identifier"]
    held = reserve_attempt(config, packet, private_ledger, clock)
    if held["fresh"]:
        require(current() == identifier, "review changed after reservation")
        receipts.save(identifier, infer(config, packet, held, inference, clock))
    receipt = receipts.load(identifier)
    settle_attempt(config, identifier, receipt, private_ledger)
    publish_attempt(config, packet, receipt, publisher, current)
    return identifier
