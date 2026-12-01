"""Validate a mock model result against trusted file and diff-line coverage."""

import re

from automation.review import REPOSITORY, SHA, digest, require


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
    require(isinstance(response, dict) and type(response.get("schema_version")) is int
            and response.get("schema_version") == 1
            and response.get("complete") is True, "incomplete review response")
    require(isinstance(response.get("summary"), str) and response["summary"].strip(),
            "review summary missing")
    require(response.get("limitations") == [], "review reported a limitation")
    coverage = response.get("coverage")
    require(isinstance(coverage, list) and all(isinstance(path, str) for path in coverage)
            and len(coverage) == len(set(coverage)) and set(coverage) == set(allowed_lines)
            and bool(coverage), "changed paths not covered exactly once")
    findings = response.get("findings")
    require(isinstance(findings, list), "missing findings")
    p2_count = 0
    for finding in findings:
        require(isinstance(finding, dict) and finding.get("severity") in ("P0", "P1", "P2"),
                "unknown severity")
        for field in ("title", "path", "scenario", "impact", "expected_behavior"):
            require(isinstance(finding.get(field), str) and finding[field].strip(),
                    "incomplete finding")
        lines = allowed_lines.get(finding["path"], {})
        side, line = finding.get("side"), finding.get("line")
        require(side in ("LEFT", "RIGHT") and type(line) is int and line > 0
                and line in lines.get(side, ()), "finding outside reviewed diff")
        p2_count += finding["severity"] == "P2"
    require(p2_count <= 3, "too many ordinary P2 findings")
    return "findings_require_triage" if findings else "mock_clean"
