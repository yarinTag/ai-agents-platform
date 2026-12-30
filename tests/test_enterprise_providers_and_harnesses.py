"""Integration tests for Bedrock, Azure OpenAI, Codex CLI, and Cursor Agent adapters."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from types import SimpleNamespace

import httpx
import pytest

from backend.security.attempt_capabilities import (
    AttemptCapabilityError, install_attempt_capabilities, mint_attempt_token, revoke_attempt_tokens,
)
from integrations.mcp_ssrf_guard import SSRFViolationError
from runtime.coding_harnesses import HarnessExecutionRequest, HarnessSecurityError, get_default_harness_registry
from runtime.providers import (
    AZURE_OPENAI_MODELS, AZURE_OPENAI_PRICING, AzureOpenAIAdapter, AzureOpenAIError, AzureOpenAIUsageError,
    BEDROCK_MODELS, BEDROCK_PRICING, BedrockAdapter, BedrockAdapterError, BedrockBudgetOutcomeUnknownError,
    PROVIDER_PRICING_USD_PER_1M,
)
from storage.hosted_budget import initialize as init_hosted_budget, reserved_total

_SECRET_KEY = 'test-signing-secret-key-at-least-32-chars'


class _TempBudgetDB:
    def __init__(self, path: Path):
        self.path = str(path)
        with self._get_connection() as conn:
            conn.execute('CREATE TABLE organizations (id TEXT PRIMARY KEY)')
            conn.execute(
                'CREATE TABLE departments (id TEXT PRIMARY KEY, name TEXT NOT NULL, organization_id TEXT NOT NULL, '
                'parent_department_id TEXT, unit_type TEXT, monthly_budget_usd REAL, budget_action TEXT, alert_threshold_pct REAL)'
            )
            conn.execute('CREATE TABLE workflow_executions (id TEXT PRIMARY KEY, department_id TEXT, total_cost_usd REAL, created_at TEXT)')
            conn.execute('CREATE TABLE workflow_builder_jobs (id TEXT PRIMARY KEY, department_id TEXT, cost_usd REAL, cost_source TEXT, created_at TEXT)')
            conn.execute('INSERT INTO organizations (id) VALUES (?)', ('org_1',))
            conn.execute(
                'INSERT INTO departments (id, name, organization_id, unit_type, monthly_budget_usd) VALUES (?, ?, ?, ?, ?)',
                ('dept_1', 'Engineering', 'org_1', 'DEPARTMENT', 100.0),
            )
            init_hosted_budget(conn)
            install_attempt_capabilities(conn)

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def _ctx(model: str, task_id: str = 'task_1'):
    return SimpleNamespace(organization_id='org_1', department_id='dept_1', execution_id='exec_1', task_id=task_id, model=model)


def _ledger_row(db: _TempBudgetDB, reservation_id: str) -> sqlite3.Row:
    with db._get_connection() as conn:
        row = conn.execute('SELECT * FROM hosted_model_requests WHERE id=?', (reservation_id,)).fetchone()
        assert row is not None
        return row


def _start_server(handler_cls):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler_cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def _public_dns(host, port, type=0):
    return [(2, 1, 6, '', ('93.184.216.34', port))]


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
           'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.com'}
    subprocess.run(['git', 'init'], cwd=str(repo_dir), env=env, check=True, capture_output=True)
    (repo_dir / 'app.py').write_text('def greet():\n    return "hello"\n', encoding='utf-8')
    subprocess.run(['git', 'add', 'app.py'], cwd=str(repo_dir), env=env, check=True, capture_output=True)
    subprocess.run(['git', 'commit', '-m', 'init'], cwd=str(repo_dir), env=env, check=True, capture_output=True)


def _mint(conn: sqlite3.Connection, *, attempt_id='att_1', ttl=900, now=None):
    return mint_attempt_token(
        conn, org_id='org_1', dept_id='dept_1', execution_id='exec_1', attempt_id=attempt_id,
        capabilities=('harness.edit',), secret_key=_SECRET_KEY, ttl_seconds=ttl, now=now,
    )


def test_catalogs_and_pricing_exports():
    assert len(BEDROCK_MODELS) == 4 and len(AZURE_OPENAI_MODELS) == 5
    assert PROVIDER_PRICING_USD_PER_1M['direct_bedrock'] == BEDROCK_PRICING
    assert PROVIDER_PRICING_USD_PER_1M['direct_azure_openai'] == AZURE_OPENAI_PRICING
    assert all(m['id'] in BEDROCK_PRICING for m in BEDROCK_MODELS)
    assert all(m['id'] in AZURE_OPENAI_PRICING for m in AZURE_OPENAI_MODELS)


def test_bedrock_region_ssrf_and_pricing_validation():
    for bad_region in ('us-east-1.evil.com', '../us-east-1', 'zz-fake-1', 'global', ''):
        with pytest.raises(BedrockAdapterError):
            BedrockAdapter(region=bad_region)
    for bad_endpoint in ('https://169.254.169.254', 'https://10.0.0.5', 'http://127.0.0.1:8000'):
        with pytest.raises(SSRFViolationError):
            BedrockAdapter(region='us-east-1', endpoint_url=bad_endpoint)
    sonnet = 'anthropic.claude-3-7-sonnet-20250219-v1:0'
    assert BedrockAdapter.estimate_cost_usd(sonnet, 1_000_000, 1_000_000) == pytest.approx(18.0)
    for args in (('unknown.model', 10, 10), (sonnet, -1, 10), (sonnet, True, 10)):
        with pytest.raises(BedrockAdapterError):
            BedrockAdapter.estimate_cost_usd(*args)


def test_bedrock_loopback_settled_and_unknown_retention(tmp_path: Path):
    state = {'mode': 'ok'}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length', '0')))
            mode = state['mode']
            if mode == 'error':
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'boom')
                return
            stop = 'max_tokens' if mode == 'truncated' else 'end_turn'
            usage = {'inputTokens': 100, 'outputTokens': 50, 'totalTokens': 999} if mode == 'bad_usage' else {
                'inputTokens': 1000, 'outputTokens': 500, 'totalTokens': 1500,
            }
            body = json.dumps({
                'output': {'message': {'role': 'assistant', 'content': [{'text': 'ok'}]}},
                'stopReason': stop, 'usage': usage,
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server, port = _start_server(Handler)
    try:
        def transport(api, payload, endpoint_url, region):
            with httpx.Client(timeout=5.0) as client:
                r = client.post(f'{endpoint_url}/{api}', json=payload)
                r.raise_for_status()
                return r.json()

        db = _TempBudgetDB(tmp_path / 'bedrock.db')
        adapter = BedrockAdapter(
            region='us-east-1', endpoint_url=f'http://127.0.0.1:{port}',
            allowed_internal_hosts=('127.0.0.1',), require_https=False, transport=transport,
        )
        model_id = 'anthropic.claude-3-7-sonnet-20250219-v1:0'
        res = adapter.invoke_with_budget(
            db, _ctx(model_id), model_id=model_id, messages=[{'role': 'user', 'content': 'ping'}], max_tokens=256,
        )
        assert res['text'] == 'ok' and res['reservation_state'] == 'SETTLED'
        row = _ledger_row(db, res['reservation_id'])
        assert row['state'] == 'SETTLED' and row['charged_micros'] == 10500

        for mode in ('bad_usage', 'truncated', 'error'):
            state['mode'] = mode
            with pytest.raises(BedrockBudgetOutcomeUnknownError) as exc:
                adapter.invoke_with_budget(
                    db, _ctx(model_id, task_id=f't_{mode}'), model_id=model_id,
                    messages=[{'role': 'user', 'content': 'ping'}], max_tokens=256,
                )
            u_row = _ledger_row(db, exc.value.reservation_id)
            assert u_row['state'] == 'UNKNOWN' and u_row['charged_micros'] is None and u_row['reserved_micros'] > 0

        with db._get_connection() as conn:
            assert reserved_total(conn, 'dept_1', datetime.now().strftime('%Y-%m') + '%') > 0
    finally:
        server.shutdown()
        server.server_close()


def test_azure_openai_ssrf_host_and_auth_validation():
    bad_cases = [
        dict(endpoint='https://evil.example.com', deployment_name='gpt4o', api_version='2024-10-21', api_key='k', resolver=_public_dns),
        dict(endpoint='https://evil-openai.azure.com', deployment_name='gpt4o', api_version='2024-10-21', api_key='k', resolver=_public_dns),
        dict(endpoint='https://myres.openai.azure.com', deployment_name='gpt4o', api_version='2024/10/21', api_key='k', resolver=_public_dns),
        dict(endpoint='https://myres.openai.azure.com', deployment_name='../evil', api_version='2024-10-21', api_key='k', resolver=_public_dns),
        dict(endpoint='https://myres.openai.azure.com', deployment_name='gpt4o', api_version='2024-10-21', api_key='k', entra_bearer_token='t', resolver=_public_dns),
    ]
    for kwargs in bad_cases:
        with pytest.raises(AzureOpenAIError):
            AzureOpenAIAdapter(**kwargs)
    for ep, resolver in (('https://169.254.169.254', None), ('http://myres.openai.azure.com', _public_dns)):
        with pytest.raises(SSRFViolationError):
            AzureOpenAIAdapter(endpoint=ep, deployment_name='gpt4o', api_version='2024-10-21', api_key='k', resolver=resolver)


def test_azure_openai_loopback_nonstream_stream_and_contradictory_usage(tmp_path: Path):
    state = {'mode': 'ok', 'headers': [], 'paths': []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', '0'))).decode('utf-8'))
            state['paths'].append(self.path)
            state['headers'].append({k.lower(): v for k, v in self.headers.items()})
            if body.get('stream'):
                events = [
                    {'id': 'c1', 'model': 'gpt-4o', 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': 'hi'}}]},
                    {'id': 'c1', 'model': 'gpt-4o', 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}],
                     'usage': {'prompt_tokens': 100, 'completion_tokens': 50, 'total_tokens': 150}},
                ]
                data = (''.join(f'data: {json.dumps(e)}\n\n' for e in events) + 'data: [DONE]\n\n').encode('utf-8')
                ctype = 'text/event-stream'
            else:
                usage = {'prompt_tokens': 200, 'completion_tokens': 100, 'total_tokens': 300} if state['mode'] == 'ok' else {
                    'prompt_tokens': 200, 'input_tokens': 999, 'completion_tokens': 100, 'total_tokens': 300,
                }
                data = json.dumps({
                    'id': 'c2', 'model': 'gpt-4o', 'usage': usage,
                    'choices': [{'message': {'role': 'assistant', 'content': 'hello'}, 'finish_reason': 'stop'}],
                }).encode('utf-8')
                ctype = 'application/json'
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):
            return

    server, port = _start_server(Handler)
    try:
        db = _TempBudgetDB(tmp_path / 'azure.db')
        adapter_key = AzureOpenAIAdapter(
            endpoint=f'http://127.0.0.1:{port}', deployment_name='gpt4o-prod', api_version='2024-10-21',
            api_key='secret-azure-key', allowed_internal_hosts=('127.0.0.1',), require_https=False,
        )
        res = adapter_key.invoke_with_budget(
            db, _ctx('gpt-4o'), model_id='gpt-4o', messages=[{'role': 'user', 'content': 'hi'}], max_tokens=256,
        )
        assert res['text'] == 'hello' and _ledger_row(db, res['reservation_id'])['state'] == 'SETTLED'
        assert state['headers'][0]['api-key'] == 'secret-azure-key'
        assert state['paths'][0] == '/openai/deployments/gpt4o-prod/chat/completions?api-version=2024-10-21'

        adapter_entra = AzureOpenAIAdapter(
            endpoint=f'http://127.0.0.1:{port}', deployment_name='gpt4o-prod', api_version='2024-10-21-preview',
            entra_bearer_token='entra-jwt-token', allowed_internal_hosts=('127.0.0.1',), require_https=False,
        )
        chunks: list[str] = []
        sres = adapter_entra.invoke_with_budget(
            db, _ctx('gpt-4o', task_id='t_stream'), model_id='gpt-4o',
            messages=[{'role': 'user', 'content': 'stream'}], max_tokens=256, stream=True, on_text=chunks.append,
        )
        assert sres['text'] == 'hi' and sres['streamed'] is True and ''.join(chunks) == 'hi'
        assert state['headers'][1]['authorization'] == 'Bearer entra-jwt-token'

        state['mode'] = 'contradictory'
        with pytest.raises(AzureOpenAIUsageError) as exc:
            adapter_key.invoke_with_budget(
                db, _ctx('gpt-4o', task_id='t_bad'), model_id='gpt-4o',
                messages=[{'role': 'user', 'content': 'hi'}], max_tokens=256,
            )
        bad_row = _ledger_row(db, exc.value.reservation_id)
        assert bad_row['state'] == 'UNKNOWN' and bad_row['charged_micros'] is None
    finally:
        server.shutdown()
        server.server_close()


def test_coding_harnesses_security_and_patch_evidence(tmp_path: Path):
    db = _TempBudgetDB(tmp_path / 'harness.db')
    repo, outside = tmp_path / 'repo', tmp_path / 'outside'
    _init_git_repo(repo)
    outside.mkdir()
    seen: list[dict] = []

    def executor(argv, *, cwd, env, timeout_seconds):
        seen.append({'argv': argv, 'cwd': cwd, 'env': env, 'timeout': timeout_seconds})
        code = (
            'from pathlib import Path; p=Path("app.py"); '
            'p.write_text(p.read_text().replace("hello","enterprise"), encoding="utf-8"); '
            'Path("added.txt").write_text("new line\\n", encoding="utf-8")'
        )
        proc = subprocess.run([sys.executable, '-c', code], cwd=str(cwd), env=env, capture_output=True, text=True, check=False)
        return {'exit_code': proc.returncode, 'stdout': 'done', 'stderr': proc.stderr, 'timed_out': False, 'pid': os.getpid()}

    os.environ['TEST_HOST_SECRET_API_KEY'] = 'should-not-leak'
    os.environ['TEST_ALLOWED_VAR'] = 'keep-me'
    try:
        with db._get_connection() as conn:
            registry = get_default_harness_registry(conn=conn, secret_key=_SECRET_KEY, executor=executor)
            assert registry.list_ids() == ('codex_cli', 'cursor_agent')
            codex, cursor = registry.get('codex_cli'), registry.get('cursor_agent')
            valid = _mint(conn, attempt_id='att_codex')

            for req_kwargs in (
                dict(organization_id='org_1', attempt_id='att_codex', workspace_root=str(tmp_path), working_dir='repo', prompt='x', capability_token=''),
                dict(organization_id='org_1', attempt_id='other_att', workspace_root=str(tmp_path), working_dir='repo', prompt='x', capability_token=valid['token']),
                dict(organization_id='org_1', attempt_id='att_exp', workspace_root=str(tmp_path), working_dir='repo', prompt='x',
                     capability_token=_mint(conn, attempt_id='att_exp', ttl=10, now=datetime.now(timezone.utc) - timedelta(hours=1))['token']),
            ):
                with pytest.raises(AttemptCapabilityError):
                    codex.prepare_sandbox(HarnessExecutionRequest(**req_kwargs))

            for bad_flag in ('--dangerously-skip-permissions', '--yolo', '--full-auto', '--no-sandbox'):
                for adapter in (codex, cursor):
                    with pytest.raises(HarnessSecurityError):
                        adapter.prepare_sandbox(HarnessExecutionRequest(
                            organization_id='org_1', attempt_id='att_codex', workspace_root=str(tmp_path),
                            working_dir='repo', prompt='fix', capability_token=valid['token'], extra_args=(bad_flag,),
                        ))

            with pytest.raises(HarnessSecurityError):
                codex.prepare_sandbox(HarnessExecutionRequest(
                    organization_id='org_1', attempt_id='att_codex', workspace_root=str(repo),
                    working_dir='../outside', prompt='fix', capability_token=valid['token'],
                ))

            link_path = repo / 'escape_link'
            try:
                os.symlink(str(outside), str(link_path), target_is_directory=True)
            except OSError:
                link_path = None
            if link_path is not None:
                with pytest.raises(HarnessSecurityError):
                    cursor.prepare_sandbox(HarnessExecutionRequest(
                        organization_id='org_1', attempt_id='att_codex', workspace_root=str(repo),
                        working_dir='escape_link', prompt='fix', capability_token=valid['token'],
                    ))
                link_path.unlink()

            rev_req = HarnessExecutionRequest(
                organization_id='org_1', attempt_id='att_rev', workspace_root=str(tmp_path),
                working_dir='repo', prompt='fix', capability_token=_mint(conn, attempt_id='att_rev')['token'],
            )
            rev_handle = codex.prepare_sandbox(rev_req)
            revoke_attempt_tokens(conn, org_id='org_1', attempt_id='att_rev', reason='cancelled')
            with pytest.raises(AttemptCapabilityError):
                codex.run_edit_step(rev_handle, rev_req)

            codex_req = HarnessExecutionRequest(
                organization_id='org_1', attempt_id='att_codex', workspace_root=str(tmp_path),
                working_dir='repo', prompt='update greeting', capability_token=valid['token'],
                model='o3-mini', approval_mode='auto-edit', env_allowlist=('TEST_ALLOWED_VAR',),
            )
            result = codex.run_edit_step(codex.prepare_sandbox(codex_req), codex_req)
            assert result.exit_code == 0 and result.termination.terminated is True
            assert result.argv[:6] == ('codex', '--approval-mode', 'auto-edit', '--quiet', '--model', 'o3-mini')
            assert 'TEST_HOST_SECRET_API_KEY' not in seen[-1]['env'] and seen[-1]['env']['TEST_ALLOWED_VAR'] == 'keep-me'
            assert result.patch is not None
            assert {'app.py', 'added.txt'} <= set(result.patch.changed_files)
            assert '-    return "hello"' in result.patch.unified_diff and '+    return "enterprise"' in result.patch.unified_diff
            assert result.patch.patch_sha256 == hashlib.sha256(result.patch.unified_diff.encode('utf-8')).hexdigest()

            cur_req = HarnessExecutionRequest(
                organization_id='org_1', attempt_id='att_cursor', workspace_root=str(tmp_path),
                working_dir='repo', prompt='inspect', capability_token=_mint(conn, attempt_id='att_cursor')['token'],
                model='claude-3.7-sonnet',
            )
            cur_result = cursor.run_edit_step(cursor.prepare_sandbox(cur_req), cur_req)
            assert cur_result.argv[:6] == ('cursor-agent', '--print', '--output-format', 'json', '--workspace', str(repo.resolve()))
            assert cur_result.termination.terminated is True
    finally:
        os.environ.pop('TEST_HOST_SECRET_API_KEY', None)
        os.environ.pop('TEST_ALLOWED_VAR', None)
