"""Local validation, CAS sync, and remote execution for Workflow-as-Code."""
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import quote, urlsplit
import uuid

import httpx
from pydantic import ValidationError
import yaml

from regression.definitions import (
    DatasetContract,
    Environment,
    ImpactMappingContract,
    Suite,
)
from workflows.parser import WorkflowParser, validate_workflow_definition

_SECRET_CONFIG_KEYS = frozenset({
    "token", "api_key", "apikey", "access_token", "bearer_token",
    "secret", "client_secret", "password", "private_key", "authorization",
})
_KEY_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    kind: str
    message: str


@dataclass
class ValidationReport:
    ok: bool
    workflows_checked: int = 0
    regression_checked: int = 0
    validated_files: list[str] = field(default_factory=list)
    errors: list[ValidationIssue] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SyncItem:
    kind: str
    path: str
    name: str
    remote_id: str | None
    action: str
    revision: int
    expected_revision: int


@dataclass
class SyncReport:
    ok: bool
    dry_run: bool
    workflows: list[SyncItem] = field(default_factory=list)
    regression_suites: list[SyncItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SyncConflictError(RuntimeError):
    """Raised on server CAS revision conflict (HTTP 409)."""


def _safe_workspace_dir(target_dir: Path) -> Path:
    base = Path(target_dir).resolve()
    root = base / ".agents-platform"
    if not root.exists() or not root.is_dir() or root.is_symlink():
        raise FileNotFoundError(f"Workspace directory not found: {root}")
    resolved = root.resolve()
    if not resolved.is_relative_to(base):
        raise ValueError("Workspace escapes target directory")
    return resolved


def _safe_children(directory: Path, suffixes: tuple[str, ...]) -> list[Path]:
    if not directory.exists():
        return []
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f"Invalid workspace subdirectory: {directory}")
    dir_resolved = directory.resolve()
    files: list[Path] = []
    for entry in sorted(dir_resolved.iterdir(), key=lambda p: p.name):
        if entry.is_symlink():
            raise ValueError(f"Refusing symlink inside workspace: {entry}")
        if entry.is_file() and entry.suffix.lower() in suffixes:
            resolved = entry.resolve()
            if not resolved.is_relative_to(dir_resolved):
                raise ValueError(f"File escapes workspace subdirectory: {entry}")
            files.append(resolved)
    return files


def _check_config_for_secrets(data: Any, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(data, dict):
        for key, value in data.items():
            dotted = f"{prefix}.{key}" if prefix else str(key)
            if str(key).strip().lower() in _SECRET_CONFIG_KEYS and value not in (None, ""):
                found.append(dotted)
            else:
                found.extend(_check_config_for_secrets(value, dotted))
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            found.extend(_check_config_for_secrets(item, f"{prefix}[{idx}]"))
    return found


def _select_regression_validator(path: Path, data: dict[str, Any]):
    if "cases" in data or path.name == "suite.json":
        return Suite
    if "image_digest" in data:
        return Environment
    if "items" in data or "rubric_sha256" in data:
        return DatasetContract
    if "rules" in data or "suite_id" in data:
        return ImpactMappingContract
    return Suite


def validate_workspace(target_dir: Path) -> ValidationReport:
    """Validate `.agents-platform/` workflows and regression specs locally."""
    errors: list[ValidationIssue] = []
    validated: list[str] = []
    try:
        root = _safe_workspace_dir(target_dir)
    except (FileNotFoundError, ValueError) as exc:
        return ValidationReport(ok=False, errors=[ValidationIssue(str(target_dir), "workspace", str(exc))])

    config_path = root / "config.yaml"
    if config_path.exists():
        try:
            if config_path.is_symlink() or not config_path.resolve().is_relative_to(root):
                raise ValueError("Unsafe config path")
            cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            if not isinstance(cfg, dict):
                raise ValueError("config.yaml must be a YAML mapping")
            secrets = _check_config_for_secrets(cfg)
            if secrets:
                raise ValueError(f"Secrets are forbidden in config.yaml ({', '.join(secrets)}); use AGENTS_PLATFORM_TOKEN")
            validated.append(str(config_path))
        except (yaml.YAMLError, ValueError, OSError) as exc:
            errors.append(ValidationIssue(str(config_path), "config", str(exc)))

    wf_files: list[Path] = []
    try:
        wf_files = _safe_children(root / "workflows", (".yaml", ".yml"))
    except ValueError as exc:
        errors.append(ValidationIssue(str(root / "workflows"), "workflow", str(exc)))

    for wf_path in wf_files:
        try:
            text = wf_path.read_text(encoding="utf-8")
            raw = yaml.safe_load(text)
            if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
                raise ValueError("Workflow YAML must be a mapping containing a 'steps' list")
            WorkflowParser.from_yaml(text)
            validate_workflow_definition(raw)
            validated.append(str(wf_path))
        except (yaml.YAMLError, ValueError, TypeError, ValidationError, OSError) as exc:
            errors.append(ValidationIssue(str(wf_path), "workflow", str(exc)))

    reg_files: list[Path] = []
    try:
        reg_files = _safe_children(root / "regression", (".json",))
    except ValueError as exc:
        errors.append(ValidationIssue(str(root / "regression"), "regression", str(exc)))

    for reg_path in reg_files:
        try:
            raw = json.loads(reg_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Regression definition JSON must be an object")
            _select_regression_validator(reg_path, raw).model_validate(raw)
            validated.append(str(reg_path))
        except (json.JSONDecodeError, ValueError, ValidationError, OSError) as exc:
            errors.append(ValidationIssue(str(reg_path), "regression", str(exc)))

    return ValidationReport(
        ok=not errors,
        workflows_checked=len(wf_files),
        regression_checked=len(reg_files),
        validated_files=validated,
        errors=errors,
    )


def _is_loopback_host(hostname: str | None) -> bool:
    return bool(hostname) and hostname.lower() in _LOOPBACK_HOSTS


def _safe_path_id(value: Any, label: str = "id") -> str:
    if not isinstance(value, str):
        raise ValueError(f"Invalid {label}: expected string")
    cleaned = value.strip()
    if not _ID_PATTERN.fullmatch(cleaned) or cleaned in (".", "..") or ".." in cleaned:
        raise ValueError(f"Invalid {label} format")
    return quote(cleaned, safe="")


def _normalize_server_url(server_url: str) -> str:
    cleaned = (server_url or "").strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError("server_url must be a valid http:// or https:// URL")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("server_url must not contain embedded credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("server_url must not contain query parameters or fragments")
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname):
        raise ValueError("server_url must use https:// for non-loopback hosts")
    return cleaned


def _auth_headers(token: str, *, idempotency_key: str | None = None) -> dict[str, str]:
    if not token or not token.strip():
        raise ValueError("Authentication token is required (set AGENTS_PLATFORM_TOKEN)")
    headers = {"Authorization": f"Bearer {token.strip()}", "Accept": "application/json"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict) and "detail" in payload:
            return str(payload["detail"])
    except Exception:
        pass
    return response.text[:300] if response.text else response.reason_phrase or "Request failed"


def _request_json(
    http_client: httpx.Client, method: str, url: str, *, headers: dict[str, str],
    params: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None,
) -> Any:
    response = http_client.request(method, url, headers=headers, params=params, json=json_body)
    if response.status_code == 409:
        raise SyncConflictError(f"HTTP 409 Conflict at {url}: {_extract_error_detail(response)}")
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code} from {url}: {_extract_error_detail(response)}")
    return response.json() if response.content else {}


def _sync_workflows(
    http_client: httpx.Client, base_url: str, headers: dict[str, str], dept: str,
    root: Path, wf_files: list[Path], dry_run: bool,
) -> list[SyncItem]:
    if not wf_files:
        return []
    remote = _request_json(http_client, "GET", f"{base_url}/api/v1/workflows",
                           headers=headers, params={"department_id": dept})
    by_id = {r["id"]: r for r in remote if isinstance(r, dict) and "id" in r}
    by_name = {r["name"]: r for r in remote if isinstance(r, dict) and "name" in r}
    items: list[SyncItem] = []

    for wf_path in wf_files:
        yaml_text = wf_path.read_text(encoding="utf-8")
        wf_def = WorkflowParser.from_yaml(yaml_text)
        rel = str(wf_path.relative_to(root))
        existing = by_id.get(wf_def.id) or by_name.get(wf_def.name)
        expected_rev = int(existing.get("revision", 1)) if existing else 0
        action = "update" if existing else "create"
        if dry_run:
            items.append(SyncItem(
                "workflow", rel, wf_def.name, existing["id"] if existing else None,
                action, expected_rev or 1, expected_rev,
            ))
            continue

        body: dict[str, Any] = {
            "name": wf_def.name,
            "department_id": dept,
            "definition_yaml": yaml_text,
            "webhook_enabled": wf_def.webhook_enabled,
        }
        if wf_def.description is not None:
            body["description"] = wf_def.description
        if wf_def.cron_expression is not None:
            body["cron_expression"] = wf_def.cron_expression
        if existing:
            body["expected_revision"] = expected_rev
            body["change_summary"] = f"CLI sync from {rel}"
            saved = _request_json(
                http_client, "PUT", f"{base_url}/api/v1/workflows/{_safe_path_id(existing['id'], 'workflow_id')}",
                headers=headers, json_body=body,
            )
        else:
            body["initially_active"] = True
            saved = _request_json(
                http_client, "POST", f"{base_url}/api/v1/workflows",
                headers=headers, json_body=body,
            )
        items.append(SyncItem(
            "workflow", rel, wf_def.name, saved["id"], action,
            int(saved.get("revision", expected_rev + 1)), expected_rev,
        ))
    return items


def _list_all_suites(
    http_client: httpx.Client, base_url: str, headers: dict[str, str], dept: str,
) -> list[dict[str, Any]]:
    suites: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = _request_json(
            http_client, "GET", f"{base_url}/api/v1/regression/suites",
            headers=headers, params={"department_id": dept, "limit": 50, "offset": offset},
        )
        if not isinstance(page, list) or not page:
            break
        suites.extend(page)
        if len(page) < 50:
            break
        offset += len(page)
    return suites


def _sync_regression_suites(
    http_client: httpx.Client, base_url: str, headers: dict[str, str], dept: str,
    root: Path, suite_files: list[tuple[Path, Suite]], dry_run: bool,
) -> list[SyncItem]:
    if not suite_files:
        return []
    remote_suites = _list_all_suites(http_client, base_url, headers, dept)
    by_name = {
        row["definition"]["name"]: row for row in remote_suites
        if isinstance(row, dict) and isinstance(row.get("definition"), dict) and "name" in row["definition"]
    }
    items: list[SyncItem] = []
    for reg_path, suite in suite_files:
        rel = str(reg_path.relative_to(root))
        existing = by_name.get(suite.name)
        expected_rev = int(existing["revision"]) if existing else 0
        action = "revise" if existing else "create"
        if dry_run:
            items.append(SyncItem(
                "regression_suite", rel, suite.name,
                existing["object_id"] if existing else None, action, expected_rev or 1, expected_rev,
            ))
            continue
        payload = suite.model_dump(mode="json")
        if existing:
            saved = _request_json(
                http_client, "POST",
                f"{base_url}/api/v1/regression/suites/{_safe_path_id(existing['object_id'], 'suite_id')}/revisions",
                headers=headers, params={"department_id": dept, "expected_revision": expected_rev}, json_body=payload,
            )
        else:
            saved = _request_json(
                http_client, "POST", f"{base_url}/api/v1/regression/suites",
                headers=headers, params={"department_id": dept}, json_body=payload,
            )
        items.append(SyncItem(
            "regression_suite", rel, suite.name, saved["object_id"], action,
            int(saved["revision"]), expected_rev,
        ))
    return items


def sync_workspace(
    target_dir: Path, *, server_url: str, token: str, department_id: str,
    dry_run: bool = False, client: httpx.Client | None = None,
) -> SyncReport:
    """Validate locally first (fail-closed), then CAS-sync workflows and suites."""
    validation = validate_workspace(target_dir)
    if not validation.ok:
        summary = "; ".join(f"{e.path}: {e.message}" for e in validation.errors)
        raise ValueError(f"Local validation failed; aborting sync: {summary}")
    base_url = _normalize_server_url(server_url)
    dept = (department_id or "").strip()
    if not dept:
        raise ValueError("department_id is required")
    headers = _auth_headers(token)

    root = _safe_workspace_dir(target_dir)
    wf_files = _safe_children(root / "workflows", (".yaml", ".yml"))
    suite_files: list[tuple[Path, Suite]] = []
    for reg_path in _safe_children(root / "regression", (".json",)):
        raw = json.loads(reg_path.read_text(encoding="utf-8"))
        if _select_regression_validator(reg_path, raw) is Suite:
            suite_files.append((reg_path, Suite.model_validate(raw)))

    own_client = client is None
    http_client = client or httpx.Client(base_url=base_url, timeout=30.0)
    try:
        workflows = _sync_workflows(http_client, base_url, headers, dept, root, wf_files, dry_run)
        suites = _sync_regression_suites(http_client, base_url, headers, dept, root, suite_files, dry_run)
    finally:
        if own_client:
            http_client.close()
    return SyncReport(ok=True, dry_run=dry_run, workflows=workflows, regression_suites=suites)


def _stream_sse(
    http_client: httpx.Client, url: str, *, headers: dict[str, str],
    params: dict[str, Any] | None = None, on_event: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with http_client.stream("GET", url, headers={**headers, "Accept": "text/event-stream"}, params=params) as resp:
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code} streaming {url}")
        current: dict[str, str] = {}
        for line in resp.iter_lines():
            if not line:
                if current:
                    raw_data = current.get("data", "")
                    try:
                        parsed_data = json.loads(raw_data) if raw_data else {}
                    except json.JSONDecodeError:
                        parsed_data = raw_data
                    event = {"id": current.get("id"), "event": current.get("event", "message"), "data": parsed_data}
                    events.append(event)
                    if on_event is not None:
                        on_event(event)
                    current = {}
                continue
            if ":" in line and not line.startswith(":"):
                field_name, value = line.split(":", 1)
                current[field_name.strip()] = value.lstrip()
    return events


def run_remote(
    server_url: str, token: str, *, kind: str, target_id: str, department_id: str,
    idempotency_key: str | None = None, payload: dict[str, Any] | None = None,
    stream: bool = False, on_event: Callable[[dict[str, Any]], None] | None = None,
    use_queue: bool | None = None, force_rerun: bool = False, background: bool = False,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Trigger a remote workflow or regression suite run with Idempotency-Key."""
    if kind not in ("workflow", "regression"):
        raise ValueError("kind must be 'workflow' or 'regression'")
    tid, dept = (target_id or "").strip(), (department_id or "").strip()
    if not tid or not dept:
        raise ValueError("target_id and department_id are required")
    tid_seg = _safe_path_id(tid, "target_id")
    base_url = _normalize_server_url(server_url)
    key = idempotency_key or f"cli-{uuid.uuid4().hex[:16]}"
    if not _KEY_PATTERN.fullmatch(key):
        raise ValueError("idempotency_key contains invalid characters or exceeds 96 chars")

    headers = _auth_headers(token, idempotency_key=key)
    own_client = client is None
    http_client = client or httpx.Client(base_url=base_url, timeout=30.0)
    try:
        if kind == "workflow":
            params = {}
            if use_queue is not None:
                params["use_queue"] = str(use_queue).lower()
            if force_rerun:
                params["force_rerun"] = "true"
            if background:
                params["background"] = "true"
            result = _request_json(
                http_client, "POST", f"{base_url}/api/v1/workflows/{tid_seg}/execute",
                headers=headers, params=params or None, json_body=payload if payload is not None else {},
            )
            if stream and isinstance(result, dict) and result.get("id"):
                exec_seg = _safe_path_id(result["id"], "execution_id")
                result["stream_events"] = _stream_sse(
                    http_client, f"{base_url}/api/v1/workflows/executions/{exec_seg}/stream",
                    headers=_auth_headers(token), on_event=on_event,
                )
            return result

        result = _request_json(
            http_client, "POST", f"{base_url}/api/v1/regression/suites/{tid_seg}/runs",
            headers=headers, params={"department_id": dept}, json_body=payload if payload is not None else {},
        )
        if stream and isinstance(result, dict) and result.get("run_id"):
            run_seg = _safe_path_id(result["run_id"], "run_id")
            result["stream_events"] = _stream_sse(
                http_client, f"{base_url}/api/v1/regression/runs/{run_seg}/stream",
                headers=_auth_headers(token), params={"department_id": dept}, on_event=on_event,
            )
        return result
    finally:
        if own_client:
            http_client.close()
