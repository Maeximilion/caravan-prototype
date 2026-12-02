"""Shared stages for the trusted manual review and deterministic integration tests."""

from datetime import datetime, timezone
import re

from automation.review import REPOSITORY, digest, require
from automation.review_adapters import PROMPT, ask_messages, publish
from automation.review_budget import maximum_cost, reserve, settle
from automation.review_collect import collect
from automation.review_result import fingerprint


def validate_config(config):
    require(config.get("mode") == "approved-inference"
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


def snapshot(config, subject, read):
    validate_config(config)
    pr, trusted_config_digest = subject()
    require(trusted_config_digest == digest(config), "trusted configuration changed")
    require(pr["user"]["node_id"] and pr["user"]["node_id"] != config["publisher_id"],
            "independent publisher required before reservation")
    manifest, lines = collect(pr, read, approved_paths=config["approved_paths"],
                              max_bytes=config["max_bytes"], publisher_id=config["publisher_id"])
    identifier = fingerprint(repository=REPOSITORY, number=pr["number"], base=manifest["base"],
                             head=manifest["head"], policy=trusted_config_digest,
                             prompt=digest(PROMPT), manifest=digest(manifest), model=config["approved_model"])
    return {"number": pr["number"], "author": pr["user"]["node_id"], "manifest": manifest,
            "lines": lines, "identifier": identifier}


def reserve_attempt(config, packet, private_ledger, clock):
    require(private_ledger.pool == config["pool"] and private_ledger.host == config["ledger_host"],
            "wrong approved ledger")
    identifier = packet["identifier"]
    now = clock()
    require(isinstance(now, datetime) and now.utcoffset() == timezone.utc.utcoffset(now), "UTC clock required")
    month = now.strftime("%Y-%m")
    amount = maximum_cost(config["input_token_bound"], config["output_token_limit"],
                          config["input_price_per_million_microusd"], config["output_price_per_million_microusd"])
    subject_name = f"{REPOSITORY}#{packet['number']}"
    def hold(entries):
        require(not any(key != identifier and e["actual"] is None and e.get("subject") == subject_name
                        for key, e in entries.items()), "another inference may still be active for this PR")
        updated = reserve(entries, identifier, expected_digest=digest(entries), month=month,
                          maximum=amount, price_version=config["approved_price_version"], cap_usd=config["max_monthly_usd"])
        if updated is not entries:
            updated[identifier]["subject"] = subject_name
        return updated
    return {"fresh": private_ledger.change(hold), "month": month, "identifier": identifier}


def infer(config, packet, reservation, inference, clock):
    month = reservation["month"]
    require(reservation["fresh"] is True and reservation["identifier"] == packet["identifier"]
            and clock().strftime("%Y-%m") == month, "fresh reservation required for this attempt")
    output, usage = ask_messages(inference, config["approved_model"], config["input_token_bound"],
                                 config["output_token_limit"], packet["manifest"], packet["lines"])
    completed_at = clock()
    require(completed_at.strftime("%Y-%m") == month, "provider billing month needs reconciliation")
    return {"fingerprint": packet["identifier"], "output": output, "usage": usage, "month": month,
            "at": completed_at.isoformat(), "model": config["approved_model"]}


def settle_attempt(config, identifier, receipt, ledger):
    require(receipt and receipt["fingerprint"] == identifier and receipt["model"] == config["approved_model"],
            "reservation is unresolved; never repeat inference")
    usage = receipt["usage"]
    costs = (usage["input_tokens"] * config["input_price_per_million_microusd"]
             + usage["output_tokens"] * config["output_price_per_million_microusd"] + 999_999) // 1_000_000
    ledger.change(lambda entries: settle(entries, identifier, expected_digest=digest(entries),
                                          provider_month=receipt["month"], actual=costs))


def publish_attempt(config, packet, receipt, publisher, still_current):
    manifest, identifier = packet["manifest"], packet["identifier"]
    evidence = {"fingerprint": identifier, "base": manifest["base"], "head": manifest["head"],
                "repository": REPOSITORY, "pr": packet["number"], "scope": "full", "previous_review": None,
                "policy": digest(config), "prompt": digest(PROMPT), "manifest": digest(manifest),
                "requested_model": config["approved_model"], "usage": receipt["usage"],
                "reservation": identifier, "at": receipt["at"]}
    publish(publisher, number=packet["number"], base=manifest["base"], head=manifest["head"],
            fingerprint=identifier, author_id=packet["author"], publisher_id=config["publisher_id"],
            output=receipt["output"], allowed_lines=packet["lines"], evidence=evidence, still_current=still_current)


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
