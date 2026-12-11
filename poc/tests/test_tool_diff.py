"""Bounded write/edit telemetry with real local workspace files."""
import asyncio
from argparse import Namespace

from runtime.direct_tools import DirectTools
from runtime.tool_activity import observe_tool_call, retain_tool_activity
from runtime.tool_diff import SNAPSHOT_BYTES, decode_snapshot, text_diff


def test_direct_file_tools_record_redacted_diffs_separately_from_tool_output(tmp_path, monkeypatch):
    monkeypatch.setenv('PLATFORM_TEST_TOKEN', 'injected-fixture-value')
    args = Namespace(add_dir=str(tmp_path), mcp_config=None, restricted=False, tools=None,
                     allowedTools='Write,Edit')
    events = []

    async def change_files():
        async with DirectTools(args) as tools:
            async with observe_tool_call('Write', 1, events.append) as observe:
                assert await tools.call('Write', {'file_path': 'test.txt', 'content': 'original\n'},
                                        observe) == 'File written.'
            async with observe_tool_call('Edit', 1, events.append) as observe:
                assert await tools.call('Edit', {
                    'file_path': 'test.txt', 'old_string': 'original', 'new_string': 'new injected-fixture-value',
                }, observe) == 'File edited.'
            async with observe_tool_call('Write', 1, events.append) as observe:
                await tools.call('Write', {'file_path': '.env', 'content': 'OPAQUE=private-value'}, observe)

    asyncio.run(change_files())
    write, edit, private = events[1::2]
    assert '+original' in write['diff']['patch']
    assert '-original' in edit['diff']['patch']
    assert '+new [REDACTED]' in edit['diff']['patch']
    assert edit['diff']['added_lines'] == edit['diff']['removed_lines'] == 1
    assert 'injected-fixture-value' not in str(events)
    assert 'diff' not in private and 'private-value' not in str(events)
    assert all('diff' not in event for event in retain_tool_activity(events))
    assert (tmp_path / 'test.txt').read_text() == 'new injected-fixture-value\n'


def test_diff_bounds_and_binary_or_private_key_omission():
    diff = text_diff('fixture.txt', '', ('a' * 100 + '\n') * 340)
    assert diff['added_lines'] == 340
    assert diff['truncated'] is True
    assert len(diff['patch'].encode()) <= 32 * 1024
    assert decode_snapshot(b'\0') is None
    assert decode_snapshot(b'x' * (SNAPSHOT_BYTES + 1)) is None
    assert text_diff('fixture.txt', '', '-----BEGIN PRIVATE KEY-----\nprivate') is None
