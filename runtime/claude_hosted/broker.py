"""Host-only, run-bound Anthropic gateway. No agent-controlled URL or real key.

The gateway listens on a private Unix socket mounted into a network-only relay,
not a TCP port on the application host. Responses are bounded. A streamed terminal event is held until usage settlement.
"""
import hmac
import json
import os
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlsplit

import httpx
from backend.security.attempt_capabilities import (
    AttemptCapabilityError, mint_attempt_token, revoke_attempt_tokens, verify_attempt_token,
)
from runtime.direct_pricing import pricing, totals
from runtime.direct_reasoning import anthropic_thinking
from runtime.mcp_bridge import MCPBridge
from runtime.reasoning_timing import ReasoningTiming
from runtime.stream_preview import StreamReasoningPreview
from storage.hosted_budget import reserve, settle, task_usage
from .broker_stream import MAX_RESPONSE, StreamUsage, forward_stream, project_usage, sse_frames

MAX_BODY = 2_000_000
UPSTREAM = 'https://api.anthropic.com/v1/messages'


def validate_request(body, context):
    if not isinstance(body, dict) or body.get('model') != context.model:
        raise ValueError('Hosted requests must use the selected model.')
    if not isinstance(body.get('messages'), list) or not body['messages']:
        raise ValueError('Hosted messages are required.')
    if len(json.dumps(body).encode()) > 80_000:
        raise ValueError('Hosted text context exceeds the conservative standard-context limit.')
    maximum = body.get('max_tokens')
    if type(maximum) is not int or not 1 <= maximum <= context.max_tokens:
        raise ValueError('Hosted output-token limit exceeded.')
    forbidden = {'container', 'mcp_servers', 'service_tier', 'speed'}
    if forbidden & set(body):
        raise ValueError('Hosted server tools and elevated service tiers are disabled.')
    for tool in body.get('tools', []):
        if not isinstance(tool, dict) or tool.get('name') not in context.tools or tool.get('type', 'custom') != 'custom':
            raise ValueError('Hosted request contains an unapproved tool.')
    def walk(value):
        if isinstance(value, dict):
            if value.get('type') in ('image', 'document', 'base64', 'url', 'redacted_thinking', 'web_search_20250305', 'web_fetch_20250910'):
                raise ValueError('Hosted requests support text-only repository analysis.')
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(body)
    thinking = body.get('thinking')
    if (isinstance(thinking, dict) and thinking.get('type') == 'adaptive' and 'display' not in thinking
            and (anthropic_thinking(context.model, maximum) or {}).get('display') == 'summarized'):
        return {**body, 'thinking': {**thinking, 'display': 'summarized'}}
    return body


def response_usage(data, streaming):
    """Missing terminal usage is an ambiguous charge, never zero."""
    try:
        if not streaming:
            return project_usage(json.loads(data).get('usage'))
        usage = StreamUsage()
        for _, event in sse_frames((data,)):
            usage.observe(event)
        return usage.complete()
    except (ValueError, TypeError, AttributeError, RecursionError):
        return None


class UnixServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, path, handler):
        if not hasattr(socket, 'AF_UNIX'):
            raise ValueError('Hosted inference requires a native Unix socket.')
        self.address_family = socket.AF_UNIX
        super().__init__(path, handler)

    def server_bind(self):
        socket.socket.bind(self.socket, self.server_address)
        self.server_name, self.server_port = 'hosted-broker', 0


class CredentialBroker:
    def __init__(self, db, context, directory):
        from runtime.engine_boundary import enforce_engine
        enforce_engine('claude_code')
        self.db, self.context = db, context
        self.token = secrets.token_urlsafe(48)
        # Keep signed claims and the signing key on the host. The worker sees only
        # the opaque, single-broker handle, including on native session resumes.
        self.attempt_id = 'hosted_' + secrets.token_hex(16)
        self._key = secrets.token_urlsafe(48)
        caps = ['model:messages', *('authorize:' + name for name in context.tools)]
        if context.connector_only:
            caps.extend('invoke:' + name for name in context.tools)
        with db._get_connection() as conn:
            self._grant = mint_attempt_token(
                conn, org_id=context.organization_id, dept_id=context.department_id,
                execution_id=context.execution_id, attempt_id=self.attempt_id,
                capabilities=caps, secret_key=self._key, ttl_seconds=3600,
            )['token']
            conn.commit()
        self.path = str(directory / 'broker.sock')
        self.server = None
        self.thread = None
        self.failed = False
        self.active = True
        self.lock = threading.Lock()
        self.calls = []
        self.completed_connector_tools = set()
        self.on_usage = None
        self.on_progress = None

    def _forward_model_stream(self, chunks, send, finish, *, summarized, credential):
        turn = len(self.calls) + 1

        def progress(phase):
            self.on_progress({'type': 'model_progress', 'phase': phase, 'turn': turn})

        def publish(event):
            self.on_progress({**event, 'provider': 'direct_anthropic', 'model': self.context.model})

        preview = (StreamReasoningPreview(None, turn, publish, private_values=(credential, self.token))
                   if self.on_progress and summarized else None)
        timing = ReasoningTiming() if preview else None

        def reasoning(summary):
            publish(preview.finalize({'type': 'reasoning_summary', 'status': 'available',
                                      'turn': turn, 'content': summary, **timing.metadata()}))

        forward_stream(chunks, send, finish, progress if self.on_progress else None,
                       reasoning if preview else None,
                       on_reasoning_delta=preview.accept if preview and not self.context.connector_only else None,
                       reasoning_timing=timing)

    def _response_chunks(self, response):
        size = 0
        for chunk in response.iter_bytes():
            if not self.active:
                raise ValueError('Hosted session closed.')
            self.context.authorize(self.db)
            size += len(chunk)
            if size > MAX_RESPONSE:
                raise ValueError('Hosted response exceeded its size limit.')
            yield chunk

    def _record_usage(self, identity, usage, estimate, rate_in, rate_out):
        if usage is None:
            raise ValueError('Hosted usage could not be safely reconciled.')
        actual = ((usage['input_tokens'] + usage['cache_read_input_tokens']
            + usage['cache_creation_input_tokens'] * 2) * rate_in
            + usage['output_tokens'] * rate_out) / 1_000_000
        settle(self.db, identity, actual, usage)
        if actual > estimate:
            raise ValueError('Hosted usage exceeded its reservation.')
        call = {'input_tokens': usage['input_tokens'] + usage['cache_read_input_tokens'] + usage['cache_creation_input_tokens'],
                'output_tokens': usage['output_tokens'], 'cost_usd': actual,
                'source': 'CONFIGURED_ESTIMATE', 'reference_cost_usd': None}
        self.calls.append(call)
        if self.on_usage:
            turn_summary = totals(self.calls)
            session_summary = turn_summary
            if getattr(self.context, 'text_only', False):
                usage = task_usage(self.db, self.context.task_id)
                complete = not usage['uncertain']
                session_summary = {
                    'calls': usage['calls'], 'input_tokens': usage['input_tokens'],
                    'output_tokens': usage['output_tokens'], 'complete': complete,
                    'cost_usd': usage['cost_usd'] if complete else None, 'known_cost_usd': usage['cost_usd'],
                    'status': ('free' if usage['cost_usd'] == 0 else 'estimated') if complete else 'unavailable',
                    'reference_cost_usd': None,
                }
            self.on_usage({'type': 'usage', 'provider': 'direct_anthropic', 'model': self.context.model,
                'turn': len(self.calls), **call, 'cost_summary': turn_summary,
                'session_cost_summary': session_summary})

    def _require(self, capability):
        from runtime.engine_boundary import enforce_engine
        enforce_engine('claude_code')
        try:
            with self.db._get_connection() as conn:
                grant = verify_attempt_token(
                    conn, self._grant, required_capability=capability, secret_key=self._key,
                    expected_org_id=self.context.organization_id, expected_attempt_id=self.attempt_id,
                )
        except AttemptCapabilityError:
            raise ValueError('Hosted authorization denied.') from None
        if (grant['department_id'], grant['execution_id']) != (
                self.context.department_id, self.context.execution_id):
            raise ValueError('Hosted authorization denied.')

    def dispatch(self, path, token, data, send_stream=None):
        if not self.active or not hmac.compare_digest(token or '', self.token):
            raise ValueError('Hosted authorization denied.')
        with self.lock:
            if self.failed or not self.active:
                raise ValueError('Hosted session is closed after a failed request.')
            _, credentials = self.context.authorize(self.db)
            route = urlsplit(path)
            if route.scheme or route.netloc or route.fragment:
                raise ValueError('Only relative broker routes are permitted.')
            if route.path == '/authorize' and not route.query:
                if not isinstance(data, dict) or data.get('tool') not in self.context.tools:
                    raise ValueError('Hosted tool access denied.')
                self._require('authorize:' + data['tool'])
                return b'{"allowed":true}', 'application/json'
            if route.path == '/tools/call' and not route.query:
                if (not self.context.connector_only or not isinstance(data, dict)
                        or set(data) != {'name', 'arguments'} or data['name'] not in self.context.tools
                        or not isinstance(data['arguments'], dict) or len(json.dumps(data).encode()) > 16_000):
                    raise ValueError('Hosted connector call denied.')
                self._require('invoke:' + data['name'])
                result = MCPBridge(self.db, self.context.task_id, hosted=True).call(data['name'], data['arguments'])
                if not self.active:
                    raise ValueError('Hosted session closed.')
                self.context.authorize(self.db)
                self._require('invoke:' + data['name'])
                self.completed_connector_tools.add(data['name'])
                return result.encode(), 'application/json'
            if route.path != '/v1/messages' or route.query not in ('', 'beta=true'):
                raise ValueError('Unsupported hosted API route.')
            self._require('model:messages')
            if len(self.calls) >= 40:
                raise ValueError('Hosted model-call limit exceeded.')
            body = validate_request(data, self.context)
            policy = pricing('direct_anthropic', self.context.model)
            if policy['rates'] is None:
                raise ValueError('Configure explicit Anthropic token prices before hosted execution.')
            rate_in, rate_out = policy['rates']
            encoded = json.dumps(body).encode()
            # UTF-8 bytes plus framing, doubled input price bounds 1h cache writes.
            estimate = ((len(encoded) * 2 + 8192) * rate_in * 2 + body['max_tokens'] * rate_out) / 1_000_000
            identity = reserve(self.db, self.context, estimate, policy)
            dispatched = False

            def finish(usage):
                self._record_usage(identity, usage, estimate, rate_in, rate_out)
                if not self.active:
                    raise ValueError('Hosted session closed.')
                self.context.authorize(self.db)
                self._require('model:messages')

            try:
                self.context.authorize(self.db)  # Recheck revocation after reserving.
                self._require('model:messages')
                key = credentials.resolve_credential('direct_anthropic')
                if not key or credentials.credential_version('direct_anthropic') != self.context.credential_version:
                    raise ValueError('Organization credential unavailable or changed.')
                with httpx.Client(timeout=httpx.Timeout(120, connect=15), follow_redirects=False,
                                  trust_env=False) as client:
                    dispatched = True
                    with client.stream('POST', UPSTREAM, json=body, headers={
                        'x-api-key': key, 'anthropic-version': '2023-06-01'}) as response:
                        if response.status_code != 200:
                            raise ValueError('Anthropic request failed; no automatic retries are permitted.')
                        chunks = self._response_chunks(response)
                        if body.get('stream') and send_stream is not None:
                            mime = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
                            if mime != 'text/event-stream':
                                raise ValueError('Hosted model returned an unexpected stream format.')
                            thinking = body.get('thinking')
                            summarized = isinstance(thinking, dict) and thinking.get('display') == 'summarized'
                            self._forward_model_stream(chunks, send_stream, finish,
                                                       summarized=summarized, credential=key)
                            return None, 'text/event-stream'
                        result = b''.join(chunks)
                finish(response_usage(result, bool(body.get('stream'))))
                return result, 'text/event-stream' if body.get('stream') else 'application/json'
            except Exception:
                settle(self.db, identity, None if dispatched else 0)  # Keep uncertain dispatched charges reserved.
                self.failed = True
                raise ValueError('Hosted model request failed or was revoked. Check policy and provider configuration.') from None

    def __enter__(self):
        broker = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                streaming = False

                def send_stream(frame):
                    nonlocal streaming
                    if not streaming:
                        streaming = True
                        self.close_connection = True
                        self.connection.settimeout(15)
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/event-stream')
                        self.send_header('Cache-Control', 'no-store')
                        self.send_header('Connection', 'close')
                        self.end_headers()
                    self.wfile.write(frame)
                    self.wfile.flush()

                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= MAX_BODY or self.headers.get('Transfer-Encoding'):
                        raise ValueError('Invalid request size.')
                    token = self.headers.get('x-api-key') or self.headers.get('Authorization', '').removeprefix('Bearer ')
                    result, mime = broker.dispatch(self.path, token, json.loads(self.rfile.read(size)), send_stream)
                    if streaming:
                        return
                    code = 200
                except Exception:
                    broker.failed = True
                    if streaming:
                        try:
                            send_stream(b'event: error\ndata: {"type":"error","error":{"type":"api_error","message":"Hosted stream ended."}}\n\n')
                        except OSError:
                            pass
                        return
                    result, mime, code = b'{"type":"error","error":{"type":"permission_error","message":"Hosted request denied."}}', 'application/json', 403
                self.send_response(code)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(result)))
                self.end_headers()
                self.wfile.write(result)
        try:
            self.server = UnixServer(self.path, Handler)
            os.chmod(self.path, 0o600)
            if os.getuid() == 0:
                os.chown(self.path, 1000, 1000)
            self.server.timeout = 1
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
            self.thread.start()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *args):
        self.active = False
        try:
            with self.db._get_connection() as conn:
                revoke_attempt_tokens(conn, org_id=self.context.organization_id, attempt_id=self.attempt_id)
                conn.commit()
        finally:
            self._close_server()

    def _close_server(self):
        if self.thread and self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(timeout=5)
        if self.server:
            self.server.server_close()
