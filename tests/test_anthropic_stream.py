"""Wire contract tests for incremental Anthropic Messages assembly."""
import json
import time

import pytest

from runtime.anthropic_stream import AnthropicStreamError, assemble_anthropic_message
from runtime.reasoning_timing import ReasoningTiming


def frames(*events):
    wire = ''.join(f"event: {event['type']}\r\ndata: {json.dumps(event, ensure_ascii=False)}\r\n\r\n"
                   for event in events).encode()
    return (wire[index:index + 3] for index in range(0, len(wire), 3))


def start():
    return {'type': 'message_start', 'message': {'role': 'assistant', 'id': 'msg_fixture',
            'content': [], 'usage': {'input_tokens': 8, 'output_tokens': 1}}}


def test_anthropic_stream_assembles_private_thinking_and_tools_before_return():
    progress = []
    visible = []
    response = assemble_anthropic_message(frames(
        start(),
        {'type': 'ping'},
        {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': ''}},
        {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'thinking_delta', 'thinking': 'סיכום'}},
        {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'signature_delta', 'signature': 'opaque'}},
        {'type': 'content_block_stop', 'index': 0},
        {'type': 'content_block_start', 'index': 1,
         'content_block': {'type': 'text', 'text': ''}},
        {'type': 'content_block_delta', 'index': 1, 'delta': {'type': 'text_delta', 'text': 'Reading a file.\n'}},
        {'type': 'content_block_stop', 'index': 1},
        {'type': 'content_block_start', 'index': 2,
         'content_block': {'type': 'tool_use', 'id': 'tool_1', 'name': 'Read', 'input': {}}},
        {'type': 'content_block_delta', 'index': 2,
         'delta': {'type': 'input_json_delta', 'partial_json': '{"file_path":'}},
        {'type': 'content_block_delta', 'index': 2,
         'delta': {'type': 'input_json_delta', 'partial_json': '"source.txt"}'}},
        {'type': 'content_block_stop', 'index': 2},
        {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}, 'usage': {'output_tokens': 6}},
        {'type': 'message_stop'},
    ), progress.append, visible.append)
    assert progress == ['responding', 'generating']
    assert ''.join(visible) == 'Reading a file.\n'
    assert response['content'][0] == {'type': 'thinking', 'thinking': 'סיכום', 'signature': 'opaque'}
    assert response['content'][2]['input'] == {'file_path': 'source.txt'}
    assert response['usage'] == {'input_tokens': 8, 'output_tokens': 6}


def test_reasoning_duration_sums_closed_thinking_intervals_without_the_gap():
    timing = ReasoningTiming()

    def chunks():
        yield from frames(start())
        for index in (0, 1):
            yield from frames({'type': 'content_block_start', 'index': index,
                               'content_block': {'type': 'thinking', 'thinking': 'Visible'}})
            assert timing.metadata() == {}
            time.sleep(0.025)
            yield from frames({'type': 'content_block_stop', 'index': index})
            time.sleep(0.1)
        yield from frames({'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'},
                           'usage': {'output_tokens': 6}}, {'type': 'message_stop'})

    started = time.monotonic_ns()
    assemble_anthropic_message(chunks(), timing=timing)
    elapsed_ms = (time.monotonic_ns() - started) // 1_000_000
    result = timing.metadata()
    assert result['duration_source'] == 'observed_blocks'
    assert 40 <= result['duration_ms'] <= elapsed_ms - 180


def test_reasoning_duration_withholds_ambiguous_or_unclosed_blocks():
    timing = ReasoningTiming()
    timing.block_started(0)
    assert timing.metadata() == {}
    timing.block_finished(0)
    assert timing.metadata()['duration_source'] == 'observed_blocks'
    timing.block_started(0)
    timing.block_finished(0)
    assert timing.metadata() == {}


@pytest.mark.parametrize('tail', [
    [],
    [{'type': 'error', 'error': {'message': 'private error'}}],
    [{'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {'output_tokens': 0}},
     {'type': 'message_stop'}],
    [{'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}, 'usage': {}},
     {'type': 'message_stop'}],
    [{'type': 'content_block_start', 'index': 3, 'content_block': {'type': 'text', 'text': ''}}],
])
def test_anthropic_stream_rejects_incomplete_or_contradictory_response(tail):
    with pytest.raises(AnthropicStreamError) as failure:
        assemble_anthropic_message(frames(start(), *tail))
    assert 'private error' not in str(failure.value)
