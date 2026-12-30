"""Argparse CLI entrypoint for Workflow-as-Code (`init`, `validate`, `sync`, `run`)."""
import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlsplit

import yaml

from .commands_init import init_workspace
from .commands_sync import (
    _is_loopback_host,
    _normalize_server_url,
    run_remote,
    sync_workspace,
    validate_workspace,
)


def _load_workspace_config(workspace: Path) -> dict[str, Any]:
    cfg_path = workspace.resolve() / ".agents-platform" / "config.yaml"
    if not cfg_path.is_file() or cfg_path.is_symlink():
        return {}
    loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def _resolve_connection(args: argparse.Namespace, workspace: Path) -> tuple[str, str, str]:
    cfg = _load_workspace_config(workspace)
    explicit_url = (getattr(args, "server_url", None) or os.environ.get("AGENTS_PLATFORM_URL") or "").strip()
    raw_cfg_url = cfg.get("server_url")
    if not explicit_url and raw_cfg_url is not None and not isinstance(raw_cfg_url, str):
        raise ValueError("server_url in config.yaml must be a string")
    server_url = explicit_url or (raw_cfg_url or "").strip()
    raw_dept = (
        getattr(args, "department_id", None)
        or os.environ.get("AGENTS_PLATFORM_DEPARTMENT_ID")
        or cfg.get("department_id")
        or ""
    )
    department_id = raw_dept.strip() if isinstance(raw_dept, str) else str(raw_dept).strip()
    token = (os.environ.get("AGENTS_PLATFORM_TOKEN") or "").strip()
    if not server_url:
        raise ValueError("Server URL is required (--server-url, AGENTS_PLATFORM_URL, or config.yaml)")
    normalized_url = _normalize_server_url(server_url)
    if not explicit_url and not _is_loopback_host(urlsplit(normalized_url).hostname):
        raise ValueError(
            "Refusing to send AGENTS_PLATFORM_TOKEN to a non-loopback server_url from config.yaml; "
            "specify --server-url or AGENTS_PLATFORM_URL explicitly."
        )
    if not department_id:
        raise ValueError("Department ID is required (--department-id or config.yaml)")
    if not token:
        raise ValueError("AGENTS_PLATFORM_TOKEN environment variable is required")
    return normalized_url, token, department_id


def _sanitize_error(exc: Exception, token: str | None = None) -> str:
    msg = str(exc) or exc.__class__.__name__
    if token and token in msg:
        msg = msg.replace(token, "[REDACTED]")
    return msg


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agents-platform",
        description="Developer CLI for Workflow-as-Code scaffolding, validation, sync, and runs.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold .agents-platform/ templates in a directory.")
    p_init.add_argument("path", nargs="?", default=".", help="Target workspace directory (default: .)")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing scaffold files.")

    p_val = sub.add_parser("validate", help="Validate local workflows and regression specs.")
    p_val.add_argument("path", nargs="?", default=".", help="Workspace directory (default: .)")
    p_val.add_argument("--json", action="store_true", help="Output validation report as JSON.")

    p_sync = sub.add_parser("sync", help="Validate locally and CAS-sync definitions to the server.")
    p_sync.add_argument("path", nargs="?", default=".", help="Workspace directory (default: .)")
    p_sync.add_argument("--server-url", help="Override server URL (or set AGENTS_PLATFORM_URL).")
    p_sync.add_argument("--department-id", help="Override department ID.")
    p_sync.add_argument("--dry-run", action="store_true", help="Plan sync without writing remotely.")
    p_sync.add_argument("--json", action="store_true", help="Output sync report as JSON.")

    p_run = sub.add_parser("run", help="Trigger a remote workflow or regression suite run.")
    p_run.add_argument("kind", choices=("workflow", "regression"), help="Target resource kind.")
    p_run.add_argument("target_id", help="Workflow ID or Regression Suite ID.")
    p_run.add_argument("--path", default=".", help="Workspace directory for config fallback.")
    p_run.add_argument("--server-url", help="Override server URL (or set AGENTS_PLATFORM_URL).")
    p_run.add_argument("--department-id", help="Override department ID.")
    p_run.add_argument("--idempotency-key", help="Explicit Idempotency-Key header value.")
    p_run.add_argument("--payload", help="JSON object payload for the run request.")
    p_run.add_argument("--stream", action="store_true", help="Stream SSE execution events.")
    p_run.add_argument("--no-queue", action="store_true", help="Execute workflow synchronously without queue.")
    p_run.add_argument("--force-rerun", action="store_true", help="Bypass workflow execution deduplication.")
    p_run.add_argument("--background", action="store_true", help="Run non-queued workflow in background.")
    p_run.add_argument("--json", action="store_true", help="Output run response as JSON.")
    return parser


def app(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    token_hint = os.environ.get("AGENTS_PLATFORM_TOKEN")

    try:
        if args.command == "init":
            created = init_workspace(Path(args.path), force=args.force)
            for path in created:
                print(f"created {path}")
            return 0

        if args.command == "validate":
            report = validate_workspace(Path(args.path))
            if args.json:
                print(json.dumps(report.to_dict(), indent=2))
            elif report.ok:
                print(
                    f"Validation passed: {report.workflows_checked} workflow(s), "
                    f"{report.regression_checked} regression spec(s)."
                )
            else:
                for issue in report.errors:
                    print(f"ERROR [{issue.kind}] {issue.path}: {issue.message}", file=sys.stderr)
            return 0 if report.ok else 1

        if args.command == "sync":
            workspace = Path(args.path)
            server_url, token, department_id = _resolve_connection(args, workspace)
            token_hint = token
            report = sync_workspace(
                workspace,
                server_url=server_url,
                token=token,
                department_id=department_id,
                dry_run=args.dry_run,
            )
            if args.json:
                print(json.dumps(report.to_dict(), indent=2))
            else:
                mode = "dry-run" if report.dry_run else "synced"
                for item in (*report.workflows, *report.regression_suites):
                    print(f"{mode} {item.kind} {item.name} ({item.action}, rev={item.revision})")
            return 0

        if args.command == "run":
            workspace = Path(args.path)
            server_url, token, department_id = _resolve_connection(args, workspace)
            token_hint = token
            payload = json.loads(args.payload) if args.payload else None
            if payload is not None and not isinstance(payload, dict):
                raise ValueError("--payload must decode to a JSON object")
            result = run_remote(
                server_url,
                token,
                kind=args.kind,
                target_id=args.target_id,
                department_id=department_id,
                idempotency_key=args.idempotency_key,
                payload=payload,
                stream=args.stream,
                use_queue=False if args.no_queue else None,
                force_rerun=args.force_rerun,
                background=args.background,
            )
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                run_ref = result.get("id") or result.get("run_id") or "unknown"
                status = result.get("status", "UNKNOWN")
                print(f"Triggered {args.kind} run {run_ref} (status={status})")
            return 0
    except Exception as exc:
        print(f"Error: {_sanitize_error(exc, token_hint)}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(app())
