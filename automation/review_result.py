"""Validate model results against trusted file and diff-line coverage."""

from enum import StrEnum
import json
import re

from automation.review import REPOSITORY, SHA, digest, require
from automation.source_check import prohibited


class RejectionReason(StrEnum):
    INVALID_JSON = "invalid_json"
    PROTECTED_TEXT = "protected_text"
    INVALID_SCHEMA = "invalid_schema"
    INCOMPLETE = "incomplete"
    LIMITATIONS = "limitations"
    PATH_COVERAGE = "path_coverage"
    INVALID_FINDINGS = "invalid_findings"
    INVALID_ANCHOR = "invalid_anchor"


class LimitationCode(StrEnum):
    MISSING_SOURCE = "missing_source"
    LIVE_EVIDENCE = "live_evidence"
    DIFF_CONTEXT = "diff_context"
    OTHER_BLOCKER = "other_blocker"


class RejectedReview(ValueError):
    """Content-free rejection that can be recorded alongside verified usage."""

    def __init__(self, reason, *, limitation_codes=()):
        super().__init__(reason.value)
        self.reason = reason
        self.limitation_codes = limitation_codes


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise RejectedReview(RejectionReason.INVALID_JSON)
    return fields


def parse_result(text, allowed_lines):
    try:
        if not isinstance(text, str):
            raise RejectedReview(RejectionReason.INVALID_JSON)
        if prohibited("model-output.txt", text.encode("utf-8")):
            raise RejectedReview(RejectionReason.PROTECTED_TEXT)
        response = json.loads(text, object_pairs_hook=unique_fields)
        decoded = json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except RejectedReview:
        raise
    except (ValueError, RecursionError):
        raise RejectedReview(RejectionReason.INVALID_JSON) from None
    # Check decoded strings as well, since JSON escapes can hide protected content.
    if prohibited("model-output.txt", decoded):
        raise RejectedReview(RejectionReason.PROTECTED_TEXT)
    checked_result(response, allowed_lines)
    return response


def fingerprint(*, repository, number, base, head, policy, prompt, manifest, model):
    """Bind the entire reviewed input to a distinct request, independent of model output."""
    require(repository == REPOSITORY and type(number) is int and number > 0,
            "unexpected review subject")
    require(SHA.fullmatch(base) and SHA.fullmatch(head), "invalid repository revision")
    require(all(re.fullmatch(r"[a-f0-9]{64}", part) for part in (policy, prompt, manifest)),
            "missing review input digest")
    require(isinstance(model, str) and model.strip(), "pinned model missing")
    return digest([repository, number, base, head, policy, prompt, manifest, "Claude", model])


def checked_result(response, allowed_lines):
    if (not isinstance(response, dict)
            or response.keys() != {"schema_version", "complete", "summary", "limitations", "coverage", "findings"}
            or type(response["schema_version"]) is not int or response["schema_version"] != 1
            or type(response["complete"]) is not bool
            or not isinstance(response["summary"], str) or not response["summary"].strip()
            or not isinstance(response["limitations"], list)
            or any(not isinstance(item, str) for item in response["limitations"])):
        raise RejectedReview(RejectionReason.INVALID_SCHEMA)
    if response["limitations"]:
        codes = tuple(code.value for code in LimitationCode if code.value in response["limitations"])
        raise RejectedReview(RejectionReason.LIMITATIONS, limitation_codes=codes)
    if not response["complete"]:
        raise RejectedReview(RejectionReason.INCOMPLETE)
    coverage = response["coverage"]
    if (not isinstance(coverage, list) or not coverage or any(not isinstance(path, str) for path in coverage)
            or len(coverage) != len(set(coverage)) or set(coverage) != set(allowed_lines)):
        raise RejectedReview(RejectionReason.PATH_COVERAGE)
    findings = response["findings"]
    if not isinstance(findings, list):
        raise RejectedReview(RejectionReason.INVALID_FINDINGS)
    p2_count = 0
    text_fields = {"title", "path", "scenario", "impact", "expected_behavior"}
    finding_fields = text_fields | {"severity", "side", "line"}
    for finding in findings:
        if (not isinstance(finding, dict) or finding.keys() != finding_fields
                or finding["severity"] not in ("P0", "P1", "P2")
                or any(not isinstance(finding[field], str) or not finding[field].strip() for field in text_fields)):
            raise RejectedReview(RejectionReason.INVALID_FINDINGS)
        lines = allowed_lines.get(finding["path"], {})
        side, line = finding["side"], finding["line"]
        if side not in ("LEFT", "RIGHT") or type(line) is not int or line <= 0 or line not in lines.get(side, ()):
            raise RejectedReview(RejectionReason.INVALID_ANCHOR)
        p2_count += finding["severity"] == "P2"
    if p2_count > 3:
        raise RejectedReview(RejectionReason.INVALID_FINDINGS)
    return "findings_require_triage" if findings else "mock_clean"
