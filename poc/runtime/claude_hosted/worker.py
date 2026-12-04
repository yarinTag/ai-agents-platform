"""Container-only SDK entrypoint. Real provider credentials never enter this process."""
import asyncio
import json
import os
import subprocess
import sys
import urllib.request
from importlib.metadata import distribution
from pathlib import Path

SDK_VERSION = '0.2.177'
CLI_VERSION = '2.1.317'
ROOT = Path('/workspace/repo')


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
            or data.get('cwd') != str(ROOT)):
        raise ValueError('SDK session does not attest the pinned CLI and repository directory.')
    session = data.get('session_id')
    if not isinstance(session, str) or not session or len(session) > 128:
        raise ValueError('SDK session identity is missing.')
    return {'type': 'system', 'subtype': 'hosted_session_started',
            'session_id': 'sdk_' + session, 'sdk_version': SDK_VERSION, 'cli_version': CLI_VERSION}


def authorize(tool, inputs, *, editing=False):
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
    request = urllib.request.Request(os.environ['ANTHROPIC_BASE_URL'] + '/authorize',
        data=json.dumps({'tool': tool}).encode(), headers={'Content-Type': 'application/json',
        'x-api-key': os.environ['ANTHROPIC_API_KEY']}, method='POST')
    with urllib.request.urlopen(request, timeout=10) as response:
        if not json.load(response).get('allowed'):
            raise ValueError('Tool authorization denied.')


async def run(config):
    cli = bundled_cli()
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, query
    editing = config.get('workspace_role') == 'edit'

    async def before(data, tool_id, context):
        name, inputs = data.get('tool_name'), data.get('tool_input') or {}
        try:
            await asyncio.to_thread(authorize, name, inputs, editing=editing)
            decision = 'allow'
        except Exception:
            decision = 'deny'
        emit({'type': 'tool_use', 'id': tool_id, 'name': name,
              'input': json.loads(json.dumps(inputs)) if len(json.dumps(inputs)) < 30000 else '[Input exceeded log limit]', 'phase': 'started' if decision == 'allow' else 'denied'})
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': decision,
                'permissionDecisionReason': 'Server-owned repository workspace policy.'}}

    async def after(data, tool_id, context):
        emit({'type': 'tool_result', 'tool_use_id': tool_id, 'content': str(data.get('tool_response', ''))[:30000]})
        return {}

    async def failed(data, tool_id, context):
        emit({'type': 'tool_result', 'tool_use_id': tool_id, 'is_error': True,
              'content': str(data.get('error', 'Tool failed.'))[:30000]})
        return {}

    options = ClaudeAgentOptions(model=config['model'], cwd=str(ROOT), cli_path=str(cli),
        system_prompt=config['system'], tools=config['tools'], allowed_tools=[],
        setting_sources=[], strict_mcp_config=True, mcp_servers={}, agents={}, plugins=[],
        permission_mode='default', max_turns=20, max_buffer_size=2_000_000,
        hooks={'PreToolUse': [HookMatcher(hooks=[before])],
               'PostToolUse': [HookMatcher(hooks=[after])],
               'PostToolUseFailure': [HookMatcher(hooks=[failed])]},
        env={'CLAUDE_CODE_MAX_OUTPUT_TOKENS': str(config['max_tokens']),
             'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', 'DISABLE_AUTOUPDATER': '1',
             'CLAUDE_CODE_MAX_RETRIES': '0'},
        extra_args={'disable-slash-commands': None})
    terminal, initialized = None, False
    async for message in query(prompt=config['prompt'], options=options):
        kind = type(message).__name__
        if kind == 'SystemMessage' and getattr(message, 'subtype', None) == 'init':
            emit(session_evidence(message.data))
            initialized = True
        elif kind == 'AssistantMessage':
            for block in message.content:
                if type(block).__name__ == 'TextBlock':
                    emit({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': block.text}]}})
                # Thinking blocks and signatures are deliberately not exported.
        elif kind == 'ResultMessage':
            terminal = message
    if terminal is None or not initialized:
        raise ValueError('SDK omitted session identity or terminal evidence.')
    failed = (terminal.subtype != 'success' or terminal.is_error or
              getattr(terminal, 'terminal_reason', None) not in (None, 'completed') or
              getattr(terminal, 'stop_reason', None) == 'refusal' or
              bool(getattr(terminal, 'permission_denials', None)))
    emit({'type': 'result', 'is_error': failed,
          'result': 'Hosted SDK task failed, was denied, or reached a limit.' if failed else str(terminal.result or '')})
    return 1 if failed else 0


def main():
    try:
        raw = sys.stdin.buffer.read(200_001)
        if len(raw) > 200_000:
            raise ValueError('Hosted input is too large.')
        return asyncio.run(run(json.loads(raw)))
    except Exception:
        emit({'type': 'result', 'is_error': True,
              'result': 'Claude Agent SDK failed. Check the pinned image, broker policy and model configuration.'})
        return 1


if __name__ == '__main__':
    sys.exit(main())
