"""HTTPS transports for isolated controller steps. No credentials are loaded on import."""

import http.client
import json
import re

from automation.review import REPOSITORY, require
from automation.review_adapters import CAS


IDENTITY_QUERY = {"query": "query { viewer { id login } }"}


def json_request(host, method, path, headers, body, *, connect=http.client.HTTPSConnection):
    require(host in ("api.github.com", "api.anthropic.com") and path.startswith("/")
            and not path.startswith("//") and not any(ord(c) < 32 for c in path),
            "unexpected transport destination")
    # A full model response may take several minutes within the protected job.
    inference = host == "api.anthropic.com" and method == "POST" and path == "/v1/messages"
    connection = connect(host, timeout=480 if inference else 90)
    try:
        payload = json.dumps(body, separators=(",", ":"), allow_nan=False).encode() if body is not None else None
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        require(200 <= response.status < 300, f"remote service returned HTTP {response.status}")
        data = response.read(8 * 1024 * 1024 + 1)
        require(len(data) <= 8 * 1024 * 1024, "provider response exceeds permitted size")
        return json.loads(data)
    finally:
        connection.close()


def github_transport(token, *, role, repository, send=json_request):
    require(isinstance(token, str) and token and role in ("reader", "ledger", "publisher"),
            "authenticated isolated GitHub role required")
    require(isinstance(repository, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", repository)
            and (role == "ledger") == (repository != REPOSITORY), "role/repository mismatch")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "Content-Type": "application/json", "User-Agent": "caravan-review-controller"}
    root = "repos/" + repository
    def request(method, path, body):
        require(not any(piece in (".", "..") for piece in path.split("/")) and "%" not in path,
                "ambiguous endpoint path")
        scoped = path == root or path.startswith(root + "/")
        if method == "GET":
            require(scoped and body is None, "out-of-scope read endpoint")
        elif role == "ledger":
            require(method == "POST" and path == "graphql" and body["query"] == CAS,
                    "out-of-scope ledger mutation")
        elif role == "publisher":
            if method == "POST" and path == "graphql" and body == IDENTITY_QUERY:
                return send("api.github.com", method, "/graphql", headers, body)
            suffix = path.removeprefix(root + "/")
            add_review = re.fullmatch(r"pulls/[1-9]\d*/reviews", suffix) and body.get("event") == "COMMENT"
            add_summary = re.fullmatch(r"issues/[1-9]\d*/comments", suffix)
            edit_summary = re.fullmatch(r"issues/comments/[1-9]\d*", suffix)
            require(scoped and (method == "POST" and (add_review or add_summary)
                                 or method == "PATCH" and edit_summary), "out-of-scope publisher action")
        else:
            raise ValueError("read-only credential cannot write")
        return send("api.github.com", method, "/" + path, headers, body)
    return request


def validate_workspace_id(workspace_id):
    require(isinstance(workspace_id, str) and re.fullmatch(r"wrkspc_[A-Za-z0-9]+", workspace_id),
            "invalid Anthropic workspace identifier")


def provider_headers(key, workspace_id):
    require(isinstance(key, str) and key and key.isascii() and key.isprintable()
            and key.strip() == key, "provider credential unavailable or invalid")
    fixed_headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if workspace_id is not None:
        validate_workspace_id(workspace_id)
        fixed_headers["anthropic-workspace-id"] = workspace_id
    return fixed_headers


def verify_model_access(key, workspace_id, model, *, send=json_request):
    headers = provider_headers(key, workspace_id)
    require(isinstance(model, str) and re.fullmatch(r"[a-z0-9-]+", model), "invalid model identifier")
    response = send("api.anthropic.com", "GET", "/v1/models/" + model,
                    {**headers, "anthropic-version": "2026-10-21"}, None)
    require(response.get("type") == "model" and response.get("id") == model, "approved model unavailable")


def messages_transport(key, *, workspace_id=None, send=json_request):
    fixed_headers = provider_headers(key, workspace_id)

    def post(path, headers, body):
        require(path == "/v1/messages" and headers == {"anthropic-version": "2026-10-21"}
                and "tools" not in body and body.get("stream") is False,
                "unexpected model endpoint or features")
        return send("api.anthropic.com", "POST", path, {**headers, **fixed_headers}, body)
    return post
