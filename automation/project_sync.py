"""Reconcile registered issues with their GitHub Project. Default is read-only.

Run python automation/project_sync.py from the repository root to preview.
Add --apply to write. Local runs use the CLI's existing project authorization.
CI supplies PROJECT_SYNC_TOKEN only in its protected job. The ephemeral repository
token writes the two derived issue labels. The main policy authorizes gates. Reviewed
governance/project.json evidence may record started/target/blocked/accepted as objects
with ISO date and reference. A closed issue or merged PR cannot establish acceptance.
"""

import argparse
import json
import os
import re
import subprocess
from datetime import date
from pathlib import Path

if __package__:
    from . import gate
else:
    import gate


PROJECT = """
query($owner:String!, $number:Int!, $cursor:String) {
  user(login:$owner) { projectV2(number:$number) {
    id title closed
    fields(first:100) { nodes { ... on ProjectV2FieldCommon {id name dataType}
      ... on ProjectV2SingleSelectField {options{id name}} } pageInfo{hasNextPage} }
    views(first:100) { nodes {id number name filter} pageInfo{hasNextPage} }
    items(first:100,after:$cursor) {pageInfo{hasNextPage endCursor}
      nodes {id isArchived content{... on Issue{id}}
        status:fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name}}
        kind:fieldValueByName(name:"Plan kind"){... on ProjectV2ItemFieldSingleSelectValue{name}}
        start:fieldValueByName(name:"Start date"){... on ProjectV2ItemFieldDateValue{date}}
        target:fieldValueByName(name:"Target date"){... on ProjectV2ItemFieldDateValue{date}}
      }
    }
  }}
}"""

ISSUES = """
query($ids:[ID!]!) {nodes(ids:$ids){... on Issue {
  id number state repository{nameWithOwner}
  labels(first:100){nodes{name} pageInfo{hasNextPage}}
  closedByPullRequestsReferences(first:100,includeClosedPrs:false) {
    nodes{id number state isDraft headRefOid baseRefName body changedFiles repository{nameWithOwner}}
    pageInfo{hasNextPage}
  }
}}}"""

STATUS_LABELS = {"status: blocked", "status: locked"}


def graphql(query, *, issue_write=False, **variables):
    payload = json.dumps({"query": query, "variables": variables}).encode()
    environment = os.environ.copy()
    issue_token = environment.pop("ISSUE_LABEL_TOKEN", None)
    if issue_write and environment.get("GITHUB_ACTIONS") == "true":
        if not issue_token:
            raise ValueError("Missing repository-scoped issue token")
        environment["GH_TOKEN"] = issue_token
    result = subprocess.run(
        ["gh", "api", "graphql", "--input", "-"], input=payload, stdout=subprocess.PIPE,
        check=True, env=environment,
    )
    response = json.loads(result.stdout)
    if response.get("errors"):
        raise ValueError(f"GitHub reported {len(response['errors'])} GraphQL errors")
    return response["data"]


def complete(connection):
    if connection["pageInfo"]["hasNextPage"]:
        raise ValueError("A nested connection exceeds the supported page size; reconcile stopped")
    return connection["nodes"]


def get_project(config):
    items = {}
    cursor = None
    while True:
        board = graphql(PROJECT, owner=config["owner"], number=config["number"],
                        cursor=cursor)["user"]["projectV2"]
        if not board or board["id"] != config["id"] or board["closed"]:
            raise ValueError("Configured live project is missing, closed or changed identity")
        for item in board["items"]["nodes"]:
            content_id = (item["content"] or {}).get("id")
            if content_id:
                if content_id in items:
                    raise ValueError("Duplicate project item for an issue")
                items[content_id] = item
        page = board["items"]["pageInfo"]
        if not page["hasNextPage"]:
            return board, items
        cursor = page["endCursor"]


def facts(records, repo):
    ids = [row["github_node_id"] for row in records]
    if len(set(ids)) != len(ids) or len({r["id"] for r in records}) != len(ids):
        raise ValueError("Duplicate issue registry identity")
    result = {}
    for start in range(0, len(ids), 20):
        for issue in graphql(ISSUES, ids=ids[start:start + 20])["nodes"]:
            if not issue or issue.get("repository", {}).get("nameWithOwner") != repo:
                raise ValueError("An issue is missing, unreadable or belongs to a different repository")
            issue["labels"] = {v["name"] for v in complete(issue["labels"])}
            issue["prs"] = complete(issue["closedByPullRequestsReferences"])
            result[issue["id"]] = issue
    for row in records:
        if result[row["github_node_id"]]["number"] != row["github_issue_number"]:
            raise ValueError("Issue registry number and node ID disagree")
    return result


def evidence_date(evidence, key):
    record = evidence.get(key)
    if record is None:
        return None
    if not record["reference"].strip():
        raise ValueError(f"Missing evidence reference for {key}")
    return date.fromisoformat(record["date"]).isoformat()


def pr_in_scope(pr, issue, policy, records, repo):
    if (pr["repository"]["nameWithOwner"] != repo or pr["baseRefName"] != "main"
            or pr["state"] != "OPEN"):
        return False
    try:
        if gate.linked_issue(pr["body"]) != issue["number"]:
            return False
    except ValueError:
        return False
    # GitHub's files endpoint caps at 3,000. Discard partial snapshots and include rename sources.
    if pr["changedFiles"] > 3000:
        return False
    result = subprocess.run(
        ["gh", "api", "--paginate", f"repos/{repo}/pulls/{pr['number']}/files?per_page=100",
         "--jq", ".[] | {path: .filename, previous: .previous_filename} | @json"],
        stdout=subprocess.PIPE, check=True,
    )
    files = [json.loads(line) for line in result.stdout.splitlines()]
    refreshed = graphql("""query($id:ID!){node(id:$id){... on PullRequest{
        headRefOid baseRefName changedFiles body state isDraft}}}""", id=pr["id"])["node"]
    if not refreshed or any(refreshed[k] != pr[k] for k in refreshed) or len(files) != pr["changedFiles"]:
        return False
    paths = [name for row in files for name in (row["path"], row.get("previous")) if name]
    try:
        gate.authorize(policy, {"issues": records}, issue_number=issue["number"], paths=paths)
    except ValueError:
        return False
    return True


def desired(row, issue, policy, evidence):
    started = evidence_date(evidence, "started")
    target = evidence_date(evidence, "target")
    accepted = evidence_date(evidence, "accepted")
    gate = row["gate"]
    eligible = (policy["project_state"] == "running" and gate == policy["active_gate"]
                and row["id"] in policy["eligible_issues"])
    known_gates = [policy["active_gate"], policy.get("suspended_gate"), *policy["completed_gates"]]
    if accepted and issue["state"] == "CLOSED" and gate in known_gates:
        status = "Done"
    elif not eligible or issue["state"] == "CLOSED" or evidence_date(evidence, "blocked"):
        status = "Blocked"
    elif issue.get("in_review"):
        status = "In review"
    elif started or issue.get("draft_in_scope"):
        status = "In progress"
    else:
        status = "Todo"
    return {"Status": status, "Plan kind": row["plan_kind"], "Start date": started,
            "Target date": target}


def label_changes(row, policy, status, current):
    """Canonical markers mirror policy and reviewed evidence; other labels are user-owned."""
    expected = set()
    if status == "Blocked":
        known = {policy["active_gate"], policy.get("suspended_gate"), *policy["completed_gates"]}
        if policy.get("bootstrap_exception") and not policy["completed_gates"]:
            known.add("G00")
        expected.add("status: blocked" if row["gate"] in known else "status: locked")
    return expected - current, (STATUS_LABELS & current) - expected


def issue_label_operations(changes, repo):
    if not changes:
        return []
    owner, name = repo.split("/")
    labels = graphql("""query($owner:String!,$name:String!){repository(owner:$owner,name:$name){
        blocked:label(name:"status: blocked"){id name} locked:label(name:"status: locked"){id name}}}""",
        owner=owner, name=name)["repository"]
    ids = {v["name"]: v["id"] for v in labels.values() if v}
    if set(ids) != STATUS_LABELS:
        raise ValueError("Required repository status labels are missing")
    operations = []
    for node, added, removed in changes:
        for action, names in (("addLabelsToLabelable", added), ("removeLabelsFromLabelable", removed)):
            if names:
                args = {"labelableId": node, "labelIds": [ids[name] for name in sorted(names)]}
                operations.append((action, args, "clientMutationId"))
    return operations


def active_filter(policy):
    active = policy["active_gate"]
    if policy["project_state"] == "running":
        if not active or not re.fullmatch(r"G\d{2}", active):
            raise ValueError("Running policy needs a valid active gate")
    else:
        if active is not None or policy["project_state"] not in {"paused", "completed"}:
            raise ValueError("Invalid project state")
        active = "inactive"
    return f'is:issue label:"gate: {active}" -label:"status: locked"'


def changes(item, target):
    keys = {"Status": ("status", "name"), "Plan kind": ("kind", "name"),
            "Start date": ("start", "date"), "Target date": ("target", "date")}
    if item and item["isArchived"]:
        raise ValueError("A registered issue is archived on the board; review its disposition")
    current = item or {}
    return {field: value for field, value in target.items()
            if (current.get(keys[field][0]) or {}).get(keys[field][1]) != value}


def write_batch(operations, *, issue_write=False):
    """Batch independent writes, using GraphQL variables for every live input."""
    for start in range(0, len(operations), 10):
        variables, definitions, calls = {}, [], []
        for index, (action, input_values, selection) in enumerate(operations[start:start + 10]):
            key = f"v{index}"
            variables[key] = input_values
            definitions.append(f"${key}:{action[0].upper() + action[1:]}Input!")
            calls.append(f"{key}:{action}(input:${key}){{{selection}}}")
        yield graphql("mutation(" + ",".join(definitions) + "){" + " ".join(calls) + "}",
                      issue_write=issue_write, **variables)


def plan(config, policy, records):
    gate.validate(policy)
    board, items = get_project(config)
    fields = {v["name"]: v for v in complete(board["fields"]) if "name" in v}
    for name in ("Status", "Plan kind", "Start date", "Target date"):
        expected = "DATE" if name.endswith("date") else "SINGLE_SELECT"
        if fields[name]["dataType"] != expected:
            raise ValueError(f"Unexpected {name} field type")
    view = next(v for v in complete(board["views"]) if v["number"] == config["active_view_number"])
    if view["name"] != "Board — Active Gate":
        raise ValueError("Active board view identity changed")
    view_filter = active_filter(policy)
    view_update = [] if view["filter"] == view_filter else [
        ("updateProjectV2View", {"viewId": view["id"], "filter": view_filter}, "clientMutationId")]
    registered = facts(records, config["repository"])
    additions, updates, markers = [], [], []
    item_ids = {k: v["id"] for k, v in items.items()}
    for row in records:
        node = row["github_node_id"]
        if node not in items:
            additions.append(node)
        issue = registered[node]
        if row["id"] in policy["eligible_issues"] and issue["state"] == "OPEN":
            for pr in issue["prs"]:
                if pr_in_scope(pr, issue, policy, records, config["repository"]):
                    if not pr["isDraft"]:
                        issue["in_review"] = True
                        break
                    issue["draft_in_scope"] = True
        wanted = desired(row, issue, policy, config["evidence"].get(row["id"], {}))
        added, removed = label_changes(row, policy, wanted["Status"], issue["labels"])
        if added or removed:
            markers.append((node, added, removed))
        for name, value in changes(items.get(node), wanted).items():
            field = fields[name]
            if value is not None and field["dataType"] == "SINGLE_SELECT":
                option = next((o for o in field["options"] if o["name"] == value), None)
                if not option:
                    raise ValueError(f"Missing project option {name}/{value}")
                value = {"singleSelectOptionId": option["id"]}
            elif value is not None:
                value = {"date": value}
            updates.append((node, field["id"], value))
    return item_ids, additions, updates, view_update, issue_label_operations(markers, config["repository"])


def reconcile(config, policy, records, apply=False):
    item_ids, additions, updates, view_update, labels = plan(config, policy, records)
    board = config["id"]
    if apply:
        for _ in write_batch(labels, issue_write=True):
            pass
        add_ops = [("addProjectV2ItemById", {"projectId": board, "contentId": node},
                    "item{id content{... on Issue{id}}}") for node in additions]
        for batch in write_batch(add_ops):
            for added in batch.values():
                item = added["item"]
                item_ids[item["content"]["id"]] = item["id"]
        operations = list(view_update)
        for node, field, value in updates:
            args = {"projectId": board, "itemId": item_ids[node], "fieldId": field}
            action = "clearProjectV2ItemFieldValue"
            if value is not None:
                action = "updateProjectV2ItemFieldValue"
                args["value"] = value
            operations.append((action, args, "clientMutationId"))
        for _ in write_batch(operations):
            pass
    return {"registered": len(records), "added": len(additions), "field_updates": len(updates),
            "view_updates": len(view_update), "issue_label_updates": len(labels), "applied": apply}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    def read(name):
        return json.loads((Path(__file__).resolve().parents[1] / "governance" / name).read_text("utf-8-sig"))
    print(json.dumps(reconcile(read("project.json"), read("gates.json"), read("issues.json")["issues"],
                               args.apply)))
