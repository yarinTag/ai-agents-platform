"""Execute an exact deployment-pinned read via the MCP Python SDK."""
import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from .tool_definitions import ToolAccessError


def allowed_request(profile, method, url):
    target, origin = urlsplit(str(url)), urlsplit(profile.url)
    if target.netloc != origin.netloc or target.scheme != origin.scheme or target.fragment:
        return False
    if profile.transport == 'http':
        return target.path == origin.path and not target.query and method in ('GET', 'POST', 'DELETE')
    if method == 'GET':
        return target.path == origin.path and not target.query
    query = parse_qsl(target.query, keep_blank_values=True)
    return (method == 'POST' and target.path == profile.sse_post_path and
            (not target.query or len(query) == 1 and query[0][0] in ('session_id', 'sessionId')
             and 0 < len(query[0][1]) <= 128))


@asynccontextmanager
async def _transport(profile, token):
    if profile.transport == 'stdio':
        from mcp import StdioServerParameters, stdio_client
        from tempfile import TemporaryDirectory
        with open(os.devnull, 'w') as errors, TemporaryDirectory(prefix='platform-mcp-') as cwd:
            server = StdioServerParameters(command=profile.command, args=profile.args, cwd=cwd)
            async with stdio_client(server, errlog=errors) as streams:
                yield streams
        return

    import httpx

    verification = profile.tls_verification()

    async def authorize_request(request):
        if not allowed_request(profile, request.method, request.url):
            raise ToolAccessError('MCP HTTP request is outside the approved endpoint.')

    async def reject_redirect(response):
        if response.is_redirect:
            raise ToolAccessError('MCP endpoint redirects are not allowed.')

    def client(**kwargs):
        headers = dict(kwargs.pop('headers', None) or {})
        if token:
            headers['Authorization'] = 'Bearer ' + token
        return httpx.AsyncClient(trust_env=False, follow_redirects=False, verify=verification,
                                 event_hooks={'request': [authorize_request], 'response': [reject_redirect]},
                                 headers=headers, **kwargs)

    if profile.transport == 'sse':
        from mcp.client.sse import sse_client
        async with sse_client(profile.url, timeout=8, sse_read_timeout=20, httpx_client_factory=client) as streams:
            yield streams
    else:
        from mcp.client.streamable_http import streamable_http_client
        async with client(timeout=httpx.Timeout(8, read=20)) as transport_client:
            async with streamable_http_client(profile.url, http_client=transport_client) as streams:
                yield streams[:2]


async def _read(profile, recipe, authorize):
    from mcp import ClientSession
    from runtime.mcp_bridge import redact_result

    token = None
    if profile.bearer_token_file:
        with Path(profile.bearer_token_file).open(encoding='ascii') as credential:
            token = credential.read(4097)
        if len(token) > 4096:
            raise ToolAccessError('MCP bearer credential is invalid.')
        token = token.strip()
        if not 8 <= len(token) <= 4096 or any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise ToolAccessError('MCP bearer credential is invalid.')
    async with asyncio.timeout(30), _transport(profile, token) as streams, ClientSession(*streams) as session:
        await session.initialize()
        authorize()
        result = await session.call_tool(recipe.tool, recipe.arguments)
        authorize()
        if (result.isError or any(block.type != 'text' for block in result.content)
                or not result.content and result.structuredContent is None):
            raise ToolAccessError('MCP read did not return a successful text result.')
        contents = redact_result({'text': [block.text for block in result.content], 'structured': result.structuredContent},
                                 (token,) if token else ())
        if len(json.dumps(contents, ensure_ascii=False, allow_nan=False).encode()) > 24_000:
            raise ToolAccessError('MCP result exceeds the context limit.')
        return contents


def execute_read(profile, resource, authorize):
    """The recipe, executable and endpoint are selected by the server, outside model input."""
    try:
        authorize()
        return asyncio.run(_read(profile, profile.resources[resource], authorize))
    except ToolAccessError:
        raise
    except Exception:
        raise ToolAccessError('MCP read failed before a successful receipt.') from None
