"""OpenAI-compatible SSE fixtures without provider traffic."""
import json

import pytest

from runtime.chat_completion_stream import ChatCompletionStreamError, assemble_chat_completion


def chunk(delta, finish=None, *, model='review-model', **fields):
    return {
        'id': 'completion', 'model': model, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}],
        **fields,
    }


def wire(*items, done=True):
    chunks = [': keepalive\r\n\r\n', *(f'data: {json.dumps(item, ensure_ascii=False)}\r\n\r\n' for item in items)]
    if done:
        chunks.append('data: [DONE]\r\n\r\n')
    raw = ''.join(chunks).encode('utf-8')
    return (raw[index:index + 3] for index in range(0, len(raw), 3))


def test_chat_completion_stream_reassembles_tools_and_private_reasoning():
    phases, visible = [], []
    result = assemble_chat_completion(wire(
        chunk({'role': 'assistant', 'content': 'קורא\n'}),
        chunk({'reasoning_details': [{'type': 'reasoning.encrypted', 'index': 0, 'data': 'private-'}],
               'tool_calls': [{'index': 0, 'id': 'tool', 'type': 'function',
                               'function': {'name': 'Read', 'arguments': '{"file_path":'}}]}),
        chunk({'reasoning_details': [{'type': 'reasoning.encrypted', 'index': 0, 'data': 'state'}],
               'tool_calls': [{'index': 0, 'function': {'arguments': '"test.txt"}'}}]}),
        chunk({}, 'tool_calls'),
        {'choices': [], 'usage': {'prompt_tokens': 10, 'completion_tokens': 6, 'cost': 0.02}},
    ), phases.append, visible.append)
    assert phases == ['responding', 'generating']
    assert visible == ['קורא\n']
    assert result['usage']['cost'] == 0.02
    message = result['choices'][0]['message']
    assert message['tool_calls'][0]['function'] == {'name': 'Read', 'arguments': '{"file_path":"test.txt"}'}
    assert message['reasoning_details'] == [{'type': 'reasoning.encrypted', 'index': 0, 'data': 'private-state'}]


def test_chat_completion_stream_keeps_refusal_out_of_tool_dispatch():
    result = assemble_chat_completion(wire(
        chunk({'refusal': 'Refused.'}),
        chunk(None, 'stop'),
        {'choices': [], 'usage': {'prompt_tokens': 10, 'completion_tokens': 6}},
    ))
    assert result['choices'][0]['finish_reason'] == 'refusal'
    assert not result['choices'][0]['message'].get('tool_calls')


@pytest.mark.parametrize('items,done', [
    ([chunk({'content': 'Draft'}), chunk({}, 'stop')], True),
    ([chunk({'content': 'Draft'}, usage={'prompt_tokens': 10, 'completion_tokens': 4}), chunk({}, 'stop')], True),
    ([chunk({'content': 'Draft'}), chunk({}, 'stop', usage={'prompt_tokens': 10, 'completion_tokens': 4})], False),
    ([chunk({'content': 'Draft'}), {'error': {'message': 'private error'}}], True),
    ([chunk({'content': 'Draft'}), chunk({}, 'stop', model='unexpected')], True),
    ([chunk({}, 'tool_calls', usage={'prompt_tokens': 10, 'completion_tokens': 4})], True),
])
def test_chat_completion_stream_rejects_incomplete_or_inconsistent_responses(items, done):
    with pytest.raises(ChatCompletionStreamError) as error:
        assemble_chat_completion(wire(*items, done=done))
    assert 'private error' not in str(error.value)
