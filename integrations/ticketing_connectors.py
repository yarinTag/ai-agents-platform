"""Signed, SSRF-protected ticketing connectors for Jira Cloud/Server and Linear."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import re
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from integrations.mcp_ssrf_guard import SSRFViolationError, validate_remote_mcp_url

_JIRA_SIG_RE = re.compile(r"^sha256=([0-9a-f]{64})$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_LINEAR_PRIORITIES = {0: "none", 1: "urgent", 2: "high", 3: "medium", 4: "low"}
_MAX_TEXT = 8000
_MAX_LABELS = 50


@dataclass(frozen=True)
class TicketEvent:
    """Normalized inbound ticketing webhook event."""

    provider: str
    delivery_id: str
    external_ticket_id: str
    title: str
    description: str
    priority: str
    labels: tuple[str, ...]
    status: str
    url: str
    event_type: str


def verify_jira_webhook_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify Jira HMAC-SHA256 webhook signature (`sha256=<hex>`) in constant time."""
    if not isinstance(raw_body, (bytes, bytearray)) or not isinstance(secret, str) or not secret:
        return False
    if not isinstance(signature_header, str):
        return False
    match = _JIRA_SIG_RE.fullmatch(signature_header.strip().lower())
    if not match:
        return False
    expected = hmac.new(secret.encode("utf-8"), bytes(raw_body), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, match.group(1))


def verify_linear_webhook_signature(raw_body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify Linear `Linear-Signature` hex HMAC-SHA256 signature in constant time."""
    if not isinstance(raw_body, (bytes, bytearray)) or not isinstance(secret, str) or not secret:
        return False
    if not isinstance(signature_header, str):
        return False
    provided = signature_header.strip().lower()
    if not _HEX64_RE.fullmatch(provided):
        return False
    expected = hmac.new(secret.encode("utf-8"), bytes(raw_body), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def _extract_adf_text(node: Any, depth: int = 0) -> str:
    if depth > 10 or node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if isinstance(node.get("text"), str):
            return node["text"]
        parts = [_extract_adf_text(child, depth + 1) for child in (node.get("content") or ())]
        return " ".join(p for p in parts if p)
    if isinstance(node, list):
        parts = [_extract_adf_text(child, depth + 1) for child in node]
        return " ".join(p for p in parts if p)
    return ""


def _bounded_str(value: Any, limit: int = _MAX_TEXT) -> str:
    if value is None:
        return ""
    return str(value).strip()[:limit]


def _normalize_labels(raw_labels: Any) -> tuple[str, ...]:
    if not isinstance(raw_labels, (list, tuple)):
        return ()
    out: list[str] = []
    for item in raw_labels[:_MAX_LABELS]:
        if isinstance(item, dict):
            val = _bounded_str(item.get("name"), 120)
        else:
            val = _bounded_str(item, 120)
        if val:
            out.append(val)
    return tuple(out)


def _fallback_delivery_id(*parts: Any) -> str:
    seed = "|".join(_bounded_str(p, 512) for p in parts)
    return "evt_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]


def parse_jira_event(payload: dict[str, Any]) -> TicketEvent:
    """Normalize a Jira webhook payload into a TicketEvent."""
    if not isinstance(payload, dict):
        raise ValueError("Jira webhook payload must be a JSON object.")
    issue = payload.get("issue")
    if not isinstance(issue, dict):
        raise ValueError("Jira webhook payload must include an 'issue' object.")
    ticket_id = _bounded_str(issue.get("key") or issue.get("id"), 128)
    if not ticket_id:
        raise ValueError("Jira issue must include a key or id.")
    fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
    priority_raw = fields.get("priority")
    priority = _bounded_str(priority_raw.get("name") if isinstance(priority_raw, dict) else priority_raw, 64)
    status_raw = fields.get("status")
    status = _bounded_str(status_raw.get("name") if isinstance(status_raw, dict) else status_raw, 64)
    event_type = _bounded_str(payload.get("webhookEvent") or payload.get("issue_event_type_name") or "jira.issue", 120)
    raw_delivery = payload.get("delivery_id") or payload.get("webhookId")
    delivery_id = (
        _bounded_str(raw_delivery, 200)
        if raw_delivery
        else _fallback_delivery_id("jira", event_type, ticket_id, payload.get("timestamp") or fields.get("updated"))
    )
    description = _bounded_str(_extract_adf_text(fields.get("description")))
    return TicketEvent(
        provider="jira",
        delivery_id=delivery_id,
        external_ticket_id=ticket_id,
        title=_bounded_str(fields.get("summary"), 512),
        description=description,
        priority=priority,
        labels=_normalize_labels(fields.get("labels")),
        status=status,
        url=_bounded_str(issue.get("self"), 1024),
        event_type=event_type,
    )


def parse_linear_event(payload: dict[str, Any]) -> TicketEvent:
    """Normalize a Linear webhook payload into a TicketEvent."""
    if not isinstance(payload, dict):
        raise ValueError("Linear webhook payload must be a JSON object.")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("Linear webhook payload must include a 'data' object.")
    ticket_id = _bounded_str(data.get("identifier") or data.get("id"), 128)
    if not ticket_id:
        raise ValueError("Linear issue data must include an identifier or id.")
    raw_priority = data.get("priorityLabel") or data.get("priority")
    if isinstance(raw_priority, int):
        priority = _LINEAR_PRIORITIES.get(raw_priority, str(raw_priority))
    else:
        priority = _bounded_str(raw_priority, 64)
    state_raw = data.get("state")
    status = _bounded_str(state_raw.get("name") if isinstance(state_raw, dict) else state_raw, 64)
    kind = _bounded_str(payload.get("type") or "Issue", 64)
    action = _bounded_str(payload.get("action") or "update", 64)
    event_type = _bounded_str(payload.get("event_type") or f"{kind}.{action}", 120)
    raw_delivery = payload.get("webhookId") or payload.get("delivery_id")
    delivery_id = (
        _bounded_str(raw_delivery, 200)
        if raw_delivery
        else _fallback_delivery_id("linear", event_type, ticket_id, data.get("updatedAt") or payload.get("webhookTimestamp"))
    )
    return TicketEvent(
        provider="linear",
        delivery_id=delivery_id,
        external_ticket_id=ticket_id,
        title=_bounded_str(data.get("title"), 512),
        description=_bounded_str(data.get("description")),
        priority=priority,
        labels=_normalize_labels(data.get("labels")),
        status=status,
        url=_bounded_str(payload.get("url") or data.get("url"), 1024),
        event_type=event_type,
    )


def _validate_ticket_key(value: str, label: str = "ticket identifier") -> str:
    cleaned = (value or "").strip()
    if not _SAFE_KEY_RE.fullmatch(cleaned) or ".." in cleaned:
        raise ValueError(f"Invalid {label}.")
    return cleaned


def _validate_base_url(
    base_url: str,
    *,
    allowed_internal_hosts: tuple[str, ...] | list[str],
    require_https: bool,
    resolver: Any,
) -> tuple[str, tuple[str, str | None, int | None]]:
    validated = validate_remote_mcp_url(
        base_url,
        allowed_internal_hosts=allowed_internal_hosts,
        require_https=require_https,
        resolver=resolver,
    ).rstrip("/")
    parsed = urlsplit(validated)
    return validated, (parsed.scheme, parsed.hostname, parsed.port)


def _make_http_client(
    *,
    origin: tuple[str, str | None, int | None],
    headers: dict[str, str],
    auth: httpx.Auth | None = None,
    timeout: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    bounded_timeout = max(1.0, min(float(timeout), 60.0))

    def _guard_request(request: httpx.Request) -> None:
        target = urlsplit(str(request.url))
        if (target.scheme, target.hostname, target.port) != origin:
            raise SSRFViolationError("Outbound ticketing request escaped validated origin.")

    def _reject_redirect(response: httpx.Response) -> None:
        if response.is_redirect:
            raise SSRFViolationError("Redirects are prohibited for outbound ticketing requests.")

    return httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=bounded_timeout,
        headers=headers,
        auth=auth,
        transport=transport,
        event_hooks={"request": [_guard_request], "response": [_reject_redirect]},
    )


class JiraClient:
    """SSRF-guarded Jira Cloud/Server REST client (never logs credentials)."""

    def __init__(
        self,
        base_url: str,
        api_token: str,
        *,
        email: str | None = None,
        timeout: float = 10.0,
        allowed_internal_hosts: tuple[str, ...] | list[str] = (),
        require_https: bool = True,
        resolver: Any = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not isinstance(api_token, str) or not api_token.strip():
            raise ValueError("Jira api_token must be a non-empty string.")
        self._base_url, self._origin = _validate_base_url(
            base_url,
            allowed_internal_hosts=allowed_internal_hosts,
            require_https=require_https,
            resolver=resolver,
        )
        self._timeout = timeout
        self._transport = transport
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if email and email.strip():
            self._auth: httpx.Auth | None = httpx.BasicAuth(email.strip(), api_token.strip())
            self._headers = headers
        else:
            self._auth = None
            self._headers = {**headers, "Authorization": f"Bearer {api_token.strip()}"}

    def __repr__(self) -> str:
        return f"JiraClient(base_url={self._base_url!r})"

    def _request(self, method: str, path: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        with _make_http_client(
            origin=self._origin,
            headers=self._headers,
            auth=self._auth,
            timeout=self._timeout,
            transport=self._transport,
        ) as client:
            response = client.request(method, url, json=json_body)
        if response.status_code >= 400:
            raise RuntimeError(f"Jira API request failed with HTTP {response.status_code}.")
        if not response.content:
            return {"status_code": response.status_code}
        data = response.json()
        return data if isinstance(data, dict) else {"data": data}

    def get_issue(self, issue_key: str) -> dict[str, Any]:
        safe_key = quote(_validate_ticket_key(issue_key, "Jira issue key"), safe="")
        return self._request("GET", f"/rest/api/3/issue/{safe_key}")

    def add_comment(self, issue_key: str, body: str) -> dict[str, Any]:
        safe_key = quote(_validate_ticket_key(issue_key, "Jira issue key"), safe="")
        text = _bounded_str(body, 4000)
        if not text:
            raise ValueError("Comment body must be non-empty.")
        payload = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
            }
        }
        return self._request("POST", f"/rest/api/3/issue/{safe_key}/comment", json_body=payload)

    def transition_issue(self, issue_key: str, transition_id: str) -> dict[str, Any]:
        safe_key = quote(_validate_ticket_key(issue_key, "Jira issue key"), safe="")
        tid = _bounded_str(transition_id, 64)
        if not tid:
            raise ValueError("Jira transition_id must be non-empty.")
        return self._request("POST", f"/rest/api/3/issue/{safe_key}/transitions", json_body={"transition": {"id": tid}})

    def update_issue_state(self, issue_key: str, state_id: str) -> dict[str, Any]:
        return self.transition_issue(issue_key, state_id)


class LinearClient:
    """SSRF-guarded Linear GraphQL client (never logs credentials)."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.linear.app/graphql",
        timeout: float = 10.0,
        allowed_internal_hosts: tuple[str, ...] | list[str] = (),
        require_https: bool = True,
        resolver: Any = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Linear api_key must be a non-empty string.")
        self._base_url, self._origin = _validate_base_url(
            base_url,
            allowed_internal_hosts=allowed_internal_hosts,
            require_https=require_https,
            resolver=resolver,
        )
        self._timeout = timeout
        self._transport = transport
        self._headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": api_key.strip(),
        }

    def __repr__(self) -> str:
        return f"LinearClient(base_url={self._base_url!r})"

    def _graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        with _make_http_client(
            origin=self._origin,
            headers=self._headers,
            timeout=self._timeout,
            transport=self._transport,
        ) as client:
            response = client.post(self._base_url, json={"query": query, "variables": variables})
        if response.status_code >= 400:
            raise RuntimeError(f"Linear API request failed with HTTP {response.status_code}.")
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Linear API returned an unexpected response envelope.")
        if payload.get("errors"):
            raise RuntimeError("Linear GraphQL operation returned errors.")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def get_issue(self, issue_id: str) -> dict[str, Any]:
        safe_id = _validate_ticket_key(issue_id, "Linear issue id")
        query = "query Issue($id: String!) { issue(id: $id) { id identifier title description url priority state { id name } } }"
        return self._graphql(query, {"id": safe_id})

    def add_comment(self, issue_id: str, body: str) -> dict[str, Any]:
        safe_id = _validate_ticket_key(issue_id, "Linear issue id")
        text = _bounded_str(body, 4000)
        if not text:
            raise ValueError("Comment body must be non-empty.")
        query = "mutation CommentCreate($input: CommentCreateInput!) { commentCreate(input: $input) { success comment { id } } }"
        return self._graphql(query, {"input": {"issueId": safe_id, "body": text}})

    def update_issue_state(self, issue_id: str, state_id: str) -> dict[str, Any]:
        safe_id = _validate_ticket_key(issue_id, "Linear issue id")
        sid = _bounded_str(state_id, 128)
        if not sid:
            raise ValueError("Linear state_id must be non-empty.")
        query = "mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) { success issue { id state { id name } } } }"
        return self._graphql(query, {"id": safe_id, "input": {"stateId": sid}})

    def transition_issue(self, issue_id: str, transition_id: str) -> dict[str, Any]:
        return self.update_issue_state(issue_id, transition_id)
