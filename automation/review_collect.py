"""Collect complete UTF-8 review input from GitHub object IDs, without checking out code."""

import base64
import hashlib
import json
from pathlib import PurePosixPath
import re

from automation.review import SHA, require
from automation.source_check import prohibited


TEXT_EXTENSIONS = {".md", ".txt", ".json", ".yml", ".yaml", ".py", ".sh", ".ps1", ".toml",
                   ".ini", ".cfg", ".cpp", ".h", ".hpp", ".cs", ".usf", ".ush", ".uproject"}
TEXT_NAMES = {".gitignore", ".gitattributes", "LICENSE", "CODEOWNERS",
              ".githooks/pre-commit", ".githooks/pre-push"}


def codex_dashboard(comment):
    if comment["user"]["node_id"] != "BOT_kgDOC98s_g":
        return None
    header = "<!-- codex-pull-request-review-summary -->\n<!-- codex-review-state:v1 "
    body = comment.get("body") or ""
    if not body.startswith(header):
        return None
    line = body[len(header):].partition("\n")[0]
    if not line.endswith(" -->"):
        return None
    try:
        statuses = json.loads(line[:-4])
    except (ValueError, RecursionError):
        return None
    if not isinstance(statuses, dict) or statuses.keys() != {"code_review", "security_review"}:
        return None
    fields = {"commit_sha", "status", "has_any_findings", "has_unresolved_findings"}
    for item in statuses.values():
        if (not isinstance(item, dict) or item.keys() != fields
                or not isinstance(item["commit_sha"], str) or not SHA.fullmatch(item["commit_sha"])
                or item["status"] not in ("queued", "pending", "running", "in_progress", "completed")
                or any(item[key] is not None and type(item[key]) is not bool
                       for key in ("has_any_findings", "has_unresolved_findings"))):
            return None
    return statuses


def pages(fetch, path, *, key, expected=None, limit=3000):
    items = []
    seen = set()
    require(expected is None or type(expected) is int and 0 <= expected <= limit,
            "collection count exceeds supported limit")
    for offset in range(0, limit + 100, 100):
        batch = fetch(f"{path}?per_page=100&page={offset // 100 + 1}")
        require(isinstance(batch, list) and len(batch) <= 100, "invalid collection page")
        for item in batch:
            identity = item[key]
            require(identity not in seen and len(items) < limit, "duplicate or oversized collection")
            seen.add(identity)
            items.append(item)
        if len(batch) < 100:
            break
    require(expected is None or len(items) == expected, "incomplete collection")
    return items


def tree(fetch, commit):
    record = fetch(f"git/commits/{commit}")
    tree_id = record["tree"]["sha"]
    require(record["sha"] == commit and SHA.fullmatch(tree_id), "unverified commit tree")
    snapshot = fetch(f"git/trees/{tree_id}?recursive=1")
    require(snapshot["sha"] == tree_id and snapshot["truncated"] is False, "incomplete Git tree")
    result = {entry["path"]: entry for entry in snapshot["tree"] if entry["type"] != "tree"}
    require(len(result) == sum(e["type"] != "tree" for e in snapshot["tree"]), "duplicate tree path")
    return result


def read_text(fetch, entry, room):
    size, oid = entry["size"], entry["sha"]
    path = entry["path"]
    require(not prohibited(path, b"") and entry["mode"] in ("100644", "100755")
            and entry["type"] == "blob" and SHA.fullmatch(oid), "ineligible file or link")
    require(type(size) is int and 0 <= size <= room, "input exceeds byte limit")
    obj = fetch(f"git/blobs/{oid}")
    require(obj["sha"] == oid and obj["encoding"] == "base64" and obj["size"] == size,
            "invalid blob metadata")
    data = base64.b64decode("".join(obj["content"].splitlines()), validate=True)
    check = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
    require(len(data) == size and check == oid, "blob is incomplete")
    require(b"\0" not in data and not prohibited(path, data), "binary or sensitive text")
    return data.decode("utf-8")


HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?")


def anchors(before, after, patch):
    """Prove every GitHub hunk and every unchanged gap against both exact blob texts."""
    if not patch:
        require(before == after, "missing diff")
        return {"LEFT": [], "RIGHT": []}
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    old_index = new_index = 0
    positions = {"LEFT": [], "RIGHT": []}
    lines = patch.split("\n")
    index = 0
    while index < len(lines):
        header = HUNK.fullmatch(lines[index])
        require(header, "unrecognized or truncated diff hunk")
        a, ac, b, bc = (int(s) if s is not None else 1 for s in header.groups())
        old_start, new_start = a - int(ac > 0), b - int(bc > 0)
        require(old_index <= old_start <= len(old) and new_index <= new_start <= len(new)
                and old[old_index:old_start] == new[new_index:new_start], "incomplete diff gap")
        old_index, new_index = old_start, new_start
        index += 1
        while index < len(lines) and not lines[index].startswith("@@ "):
            part = lines[index]
            require(part and part[0] in " +-", "invalid diff line")
            index += 1
            no_newline = index < len(lines) and lines[index] == "\\ No newline at end of file"
            index += int(no_newline)
            content = part[1:] + ("" if no_newline else "\n")
            if part[0] in (" ", "-"):
                require(old_index < len(old) and old[old_index] == content, "diff/base mismatch")
                old_index += 1
                if part[0] == "-":
                    positions["LEFT"].append(old_index)
            if part[0] in (" ", "+"):
                require(new_index < len(new) and new[new_index] == content, "diff/head mismatch")
                new_index += 1
                if part[0] == "+":
                    positions["RIGHT"].append(new_index)
        require((old_index, new_index) == (old_start + ac, new_start + bc), "truncated hunk")
    require(old[old_index:] == new[new_index:], "missing trailing diff")
    return positions


def inclusive_ranges(lines):
    ranges = []
    for line in lines:
        if ranges and line == ranges[-1][1] + 1:
            ranges[-1][1] = line
        else:
            ranges.append([line, line])
    return ranges


def context_path(path):
    if not isinstance(path, str) or "\\" in path or ":" in path:
        return False
    name = PurePosixPath(path)
    return (name.as_posix() == path and not name.is_absolute() and ".." not in name.parts
            and (name.suffix.lower() in TEXT_EXTENSIONS or path in TEXT_NAMES)
            and not prohibited(path, b""))


def collect(pr, fetch, *, approved_paths, max_bytes, publisher_id=None, include_changed_text=False,
            reference_paths_by_change=None):
    """Include trusted context and, when authorized, verified changed text from the public repository."""
    number, base, head = pr["number"], pr["base"]["sha"], pr["head"]["sha"]
    require(type(number) is int and number > 0 and SHA.fullmatch(base) and SHA.fullmatch(head),
            "invalid source revision")
    require(type(max_bytes) is int and max_bytes > 0 and approved_paths, "input limit or scope missing")
    comparison = fetch(f"compare/{base}...{head}?per_page=1")
    require(comparison["merge_base_commit"]["sha"] == base, "update branch against current main first")
    left, right = tree(fetch, base), tree(fetch, head)
    changed = {path for path in left.keys() | right.keys() if left.get(path) != right.get(path)}
    files = pages(fetch, f"pulls/{number}/files", key="filename", expected=pr["changed_files"])
    reported = {item["filename"] for item in files}
    reported.update(item["previous_filename"] for item in files if item["status"] == "renamed")
    approved_paths = set(approved_paths)
    if include_changed_text:
        approved_paths.update(changed)
    require(changed == reported and changed and changed <= approved_paths,
            "trusted path scope or changed-file metadata is incomplete")

    if reference_paths_by_change is not None:
        require(isinstance(reference_paths_by_change, dict), "invalid reference path policy")
        for trigger, references in reference_paths_by_change.items():
            require(context_path(trigger) and isinstance(references, list) and references
                    and all(context_path(path) for path in references), "invalid reference path policy")
            # Only original tree changes select context, including rename sources.
            if trigger in changed:
                approved_paths.update(references)

    texts, room = {}, max_bytes
    for path in sorted(approved_paths):
        require(context_path(path) and (path in left or path in right),
                "unknown or excluded context path")
        sides = {}
        for side, snapshot in (("base", left), ("head", right)):
            if path in snapshot:
                body = read_text(fetch, snapshot[path], room)
                room -= len(body.encode())
                sides[side] = body
        texts[path] = sides

    diff, allowed_lines = {}, {}
    for item in files:
        path, status = item["filename"], item["status"]
        require(status in ("added", "removed", "renamed", "modified"), "unsupported change type")
        old_path = item["previous_filename"] if status == "renamed" else path
        patch = item.get("patch", "")
        allowed_lines[path] = anchors(texts[old_path].get("base", ""), texts[path].get("head", ""), patch)
        diff[path] = {"status": status, "old_path": old_path, "patch": patch}
    commits = pages(fetch, f"pulls/{number}/commits", key="sha", expected=pr["commits"], limit=250)
    require(commits and commits[-1]["sha"] == head, "commit history ends at a different head")
    discussion = {}
    own_review_ids = set()
    for name, endpoint, count in (("reviews", f"pulls/{number}/reviews", None),
                                  ("inline", f"pulls/{number}/comments", pr["review_comments"]),
                                  ("comments", f"issues/{number}/comments", pr["comments"])):
        rows = pages(fetch, endpoint, key="id", expected=count)
        selected = []
        for row in rows:
            body = row["body"] or ""
            ours = bool(publisher_id) and row["user"]["node_id"] == publisher_id
            dashboard = codex_dashboard(row) if name == "comments" else None
            if dashboard and all(not (item["has_any_findings"] or item["has_unresolved_findings"])
                                 for item in dashboard.values()):
                continue
            if ours and (body.startswith("<!-- caravan-review:") or
                         row.get("pull_request_review_id") in own_review_ids):
                if name == "reviews":
                    own_review_ids.add(row["id"])
                continue
            selected.append({key: row.get(key) for key in ("id", "body", "state", "path", "line",
                                                             "side", "in_reply_to_id", "commit_id")})
        discussion[name] = selected
    changed_lines = {path: {side: inclusive_ranges(lines) for side, lines in sides.items()}
                     for path, sides in sorted(allowed_lines.items())}
    manifest = {"base": base, "head": head, "title": pr["title"], "body": pr["body"],
                "changed_lines": changed_lines,
                "text": texts, "diff": diff, "discussion": discussion,
                "commits": [{"sha": c["sha"], "message": c["commit"]["message"]} for c in commits]}
    payload = json.dumps(manifest, ensure_ascii=False).encode()
    require(len(payload) <= max_bytes and not prohibited("review-input.txt", payload),
            "entire manifest exceeds limit or includes protected material")
    return manifest, allowed_lines
