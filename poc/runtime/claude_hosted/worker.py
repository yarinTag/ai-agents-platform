"""Container-only SDK entrypoint. Real provider credentials never enter this process."""
import asyncio
import json
import os
import subprocess
import sys
import urllib.request
from importlib.metadata import distribution
from pathlib import Path
if __package__:
    from .session_wire import MAX_TRANSCRIPT, checkpoint_frames, read_invocation, require_session_id
else:  # The container runs this trusted source directly.
    from session_wire import MAX_TRANSCRIPT, checkpoint_frames, read_invocation, require_session_id

SDK_VERSION = '0.2.177'
CLI_VERSION = '2.1.317'
WORKSPACE_PATH = '/workspace/repo'
ROOT = Path(WORKSPACE_PATH)
MCP_PREFIX = 'mcp__platform__'


def emit(event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def bundled_cli():
    package = distribution('claude-agent-sdk')
    if package.version != SDK_VERSION:
        raise ValueError('Hosted SDK version differs from the worker pin.')
    binary = Path(package.locate_file('claude_agent_sdk/_bundled/claude'))
    if not binary.is_absolute() or binary.is_symlink() or not binary.is_file():
        raise ValueError('The pinned SDK wheel must contain a bundled native CLI.')
    result = subprocess.run([str(binary), '--version'], cwd='/app', capture_output=True,
                            text=True, timeout=10, check=False)
    words = result.stdout.strip().split()
    if result.returncode != 0 or words[:1] != [CLI_VERSION]:
        raise ValueError('Hosted CLI version differs from the worker pin.')
    return binary


def session_evidence(data):
    if (not isinstance(data, dict) or data.get('claude_code_version') != CLI_VERSION
            or data.get('cwd') != WORKSPACE_PATH):
        raise ValueError('SDK session does not attest the pinned CLI and repository directory.')
    session = data.get('session_id')
    if not isinstance(session, str) or not session or len(session) > 128:
        raise ValueError('SDK session identity is missing.')
    return {'type': 'system', 'subtype': 'hosted_session_started',
            'session_id': 'sdk_' + session, 'sdk_version': SDK_VERSION, 'cli_version': CLI_VERSION}


def _broker_post(path, payload, timeout):
    request = urllib.request.Request(os.environ['ANTHROPIC_BASE_URL'] + path,
        data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json',
        'x-api-key': os.environ['ANTHROPIC_API_KEY']}, method='POST')
    with urllib.request.urlopen(request, timeout=timeout) as response:
        size = 30_001 if path == '/tools/call' else 1025
        body = response.read(size)
        if len(body) == size:
            raise ValueError('Hosted tool response is too large.')
        return json.loads(body)


def authorize(tool, inputs, *, editing=False, connector_names=()):
    if connector_names:
        if tool not in connector_names or not _broker_post('/authorize', {'tool': tool}, 10).get('allowed'):
            raise ValueError('Hosted connector authorization denied.')
        return
    allowed = ('Read', 'Glob', 'Grep', 'Write', 'Edit') if editing else ('Read', 'Glob', 'Grep')
    if tool not in allowed:
        raise ValueError('Tool is not permitted.')
    path = inputs.get('file_path') if tool in ('Read', 'Write', 'Edit') else inputs.get('path', '.')
    if not isinstance(path, str) or not (ROOT / path).resolve().is_relative_to(ROOT):
        raise ValueError('Tool path must stay inside the repository.')
    if tool in ('Write', 'Edit'):
        candidate = ROOT / path
        relative = candidate.relative_to(ROOT)
        if not relative.parts or any(part == '..' or part.casefold() == '.git' for part in relative.parts):
            raise ValueError('Edit path must identify a local repository file.')
        if any(item.is_symlink() for item in (candidate, *candidate.parents) if item != ROOT):
            raise ValueError('Edit paths cannot traverse symbolic links.')
    if not _broker_post('/authorize', {'tool': tool}, 10).get('allowed'):
        raise ValueError('Tool authorization denied.')


def sdk_connector_proxy(inventory):
    from claude_agent_sdk import create_sdk_mcp_server, tool

    def wrap(entry):
        alias = entry['name']

        @tool(alias.removeprefix(MCP_PREFIX), entry['description'], entry['input_schema'])
        async def call(inputs):
            try:
                output = await asyncio.to_thread(_broker_post, '/tools/call', {'name': alias, 'arguments': inputs}, 45)
                return {'content': [{'type': 'text', 'text': json.dumps(output, ensure_ascii=False)}]}
            except Exception:
                return {'isError': True, 'content': [{'type': 'text', 'text': 'Hosted connector call failed.'}]}
        return call

    return create_sdk_mcp_server(name='platform', tools=[wrap(entry) for entry in inventory])


async def messages(prompt, options, connector_mode):
    from claude_agent_sdk import ClaudeSDKClient, query
    if connector_mode:
        async with ClaudeSDKClient(options=options) as client:
            await client.query(prompt)
            async for message in client.receive_response():
                yield message
    else:
        async for message in query(prompt=prompt, options=options):
            yield message


def transcript_path(native_id):
    # The pinned CLI replaces every non-alphanumeric character in cwd with '-'.
    return Path('/tmp/claude/projects/-workspace-repo') / (require_session_id(native_id) + '.jsonl')


async def run(config, transcript=None):
    cli = bundled_cli()
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher
    editing = config.get('workspace_role') == 'edit'
    connector_inventory = config.get('connector_tools') or []
    connector_names = tuple(entry['name'] for entry in connector_inventory)
    checkpoint = config.get('checkpoint') is True
    resume_id = config.get('resume_id')
    if checkpoint and (editing or connector_names or config['tools']):
        raise ValueError('Persistent hosted sessions require tool-free execution.')
    if resume_id is not None:
        if not checkpoint or transcript is None:
            raise ValueError('Hosted resume requires a private transcript.')
        path = transcript_path(resume_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with path.open('xb') as stream:
            stream.write(transcript)
    if connector_names and (list(connector_names) != config['tools']
                            or not all(name.startswith(MCP_PREFIX) for name in connector_names)):
        raise ValueError('Hosted connector inventory is inconsistent.')

    async def before(data, tool_id, context):
        name, inputs = data.get('tool_name'), data.get('tool_input') or {}
        try:
            await asyncio.to_thread(authorize, name, inputs, editing=editing, connector_names=connector_names)
            decision = 'allow'
        except Exception:
            decision = 'deny'
        emit({'type': 'tool_use', 'id': tool_id, 'name': name,
              'input': {} if connector_names else (inputs if len(json.dumps(inputs)) < 30000 else '[Input exceeded log limit]'),
              'phase': 'started' if decision == 'allow' else 'denied'})
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': decision,
                'permissionDecisionReason': 'Server-owned repository workspace policy.'}}

    async def after(data, tool_id, context):
        emit({'type': 'tool_result', 'tool_use_id': tool_id,
              'content': 'Hosted connector response received.' if connector_names else str(data.get('tool_response', ''))[:30000]})
        return {}

    async def failed(data, tool_id, context):
        emit({'type': 'tool_result', 'tool_use_id': tool_id, 'is_error': True,
              'content': 'Hosted connector failed.' if connector_names else str(data.get('error', 'Tool failed.'))[:30000]})
        return {}

    options = ClaudeAgentOptions(model=config['model'], cwd=WORKSPACE_PATH, cli_path=str(cli), resume=resume_id,
        system_prompt=config['system'], tools=[] if connector_names else config['tools'], allowed_tools=list(connector_names),
        setting_sources=[], strict_mcp_config=True,
        mcp_servers={'platform': sdk_connector_proxy(connector_inventory)} if connector_names else {}, agents={}, plugins=[],
        permission_mode='default', max_turns=20, max_buffer_size=2_000_000,
        hooks={'PreToolUse': [HookMatcher(hooks=[before])],
               'PostToolUse': [HookMatcher(hooks=[after])],
               'PostToolUseFailure': [HookMatcher(hooks=[failed])]},
        env={'CLAUDE_CODE_MAX_OUTPUT_TOKENS': str(config['max_tokens']),
             'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', 'DISABLE_AUTOUPDATER': '1',
             'CLAUDE_CODE_MAX_RETRIES': '0'},
        extra_args={'disable-slash-commands': None})
    terminal, native_id = None, None
    async for message in messages(config['prompt'], options, bool(connector_names)):
        kind = type(message).__name__
        if kind == 'SystemMessage' and getattr(message, 'subtype', None) == 'init':
            evidence = session_evidence(message.data)
            current = require_session_id(evidence['session_id'].removeprefix('sdk_'))
            if native_id is not None or (resume_id is not None and current != resume_id):
                raise ValueError('Hosted CLI started a different session.')
            native_id = current
            emit(evidence)
        elif kind == 'AssistantMessage':
            for block in message.content:
                if type(block).__name__ == 'TextBlock':
                    emit({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': block.text}]}})
                # Thinking blocks and signatures are deliberately not exported.
        elif kind == 'ResultMessage':
            if terminal is not None:
                raise ValueError('Hosted CLI emitted multiple terminal messages.')
            terminal = message
    if terminal is None or native_id is None or getattr(terminal, 'session_id', None) != native_id:
        raise ValueError('SDK omitted session identity or terminal evidence.')
    failed = (terminal.subtype != 'success' or terminal.is_error or
              getattr(terminal, 'terminal_reason', None) not in (None, 'completed') or
              getattr(terminal, 'stop_reason', None) == 'refusal' or
              bool(getattr(terminal, 'permission_denials', None)))
    if checkpoint and not failed:
        path = transcript_path(native_id)
        if path.is_symlink() or not path.is_file():
            raise ValueError('The hosted session transcript is unavailable.')
        with path.open('rb') as stream:
            payload = stream.read(MAX_TRANSCRIPT + 1)
        if transcript is not None and (len(payload) <= len(transcript) or not payload.startswith(transcript)):
            raise ValueError('The hosted session did not append to its restored transcript.')
        for frame in checkpoint_frames(payload, native_id):
            emit(frame)
    emit({'type': 'result', 'is_error': failed,
          'result': 'Hosted SDK task failed, was denied, or reached a limit.' if failed else str(terminal.result or '')})
    return 1 if failed else 0


def main():
    try:
        config, transcript = read_invocation(sys.stdin.buffer)
        return asyncio.run(run(config, transcript))
    except Exception:
        emit({'type': 'result', 'is_error': True,
              'result': 'Claude Agent SDK failed. Check the pinned image, broker policy and model configuration.'})
        return 1


if __name__ == '__main__':
    sys.exit(main())
