"""Untrusted accounting evidence; no model or network execution."""
import json
import pytest
from runtime.claude_hosted.broker import response_usage
from storage.hosted_budget import reserve, settle, task_usage
from test_workflow_chat import setup
from poc.tests.test_claude_hosted import hosted

START = {'type': 'message_start', 'message': {'usage': {
    'input_tokens': 100, 'output_tokens': 0, 'cache_read_input_tokens': 20}}}
DELTA = {'type': 'message_delta', 'usage': {'output_tokens': 25}}
STOP = {'type': 'message_stop'}


def wire(events):
    return ''.join('data: ' + json.dumps(event) + '\n\n' for event in events).encode()


@pytest.mark.parametrize('events', [
    [STOP, START, DELTA], [DELTA, START, STOP], [START, STOP],
    [START, START, DELTA, STOP], [START, DELTA, STOP, STOP],
    [START, DELTA, STOP, DELTA], [START, DELTA],
    [START, DELTA, {'type': 'message_delta', 'usage': {'output_tokens': 1}}, STOP],
    [START, {'type': 'message_delta', 'usage': {'output_tokens': True}}, STOP],
    [START, {'type': 'message_delta', 'usage': {'output_tokens': 25, 'input_tokens': 1}}, STOP],
    [START, {'type': 'message_delta', 'usage': []}, STOP],
    [START, {'type': 'message_delta'}, STOP],
    [{'type': 'message_start', 'message': {'usage': {'input_tokens': -1, 'output_tokens': 0}}}, DELTA, STOP],
    [START, DELTA, STOP, {'type': 'error'}], [[], START, DELTA, STOP],
])
def test_contradictory_or_incomplete_stream_is_unknown(events):
    assert response_usage(wire(events), True) is None


@pytest.mark.parametrize('data,streaming', [
    (b'not json', False), (b'[]', False), (b'null', False),
    (b'{"usage":[]}', False), (b'data: not json\n\n', True),
    (b'data: \xff\n\n', True),
])
def test_malformed_evidence_is_unknown_without_parser_exception(data, streaming):
    assert response_usage(data, streaming) is None


def test_valid_stream_preserves_cumulative_counts_and_cache_usage():
    events = [{'type': 'ping'}, START, {'type': 'content_block_start', 'index': 0},
              DELTA, {'type': 'message_delta', 'usage': {'output_tokens': 30}}, STOP,
              {'type': 'ping'}]
    assert response_usage(wire(events), True) == {
        'input_tokens': 100, 'output_tokens': 30, 'cache_read_input_tokens': 20,
        'cache_creation_input_tokens': 0}


def test_sse_data_colon_accepts_the_optional_single_space():
    standard = wire([START, DELTA, STOP])
    compact = standard.replace(b'data: ', b'data:')
    assert response_usage(compact, True) == response_usage(standard, True)
    assert response_usage(compact, True)['output_tokens'] == 25
    assert response_usage(b'{"usage":{"input_tokens":0,"output_tokens":0}}', False) == {
        'input_tokens': 0, 'output_tokens': 0, 'cache_read_input_tokens': 0,
        'cache_creation_input_tokens': 0}


def test_unknown_evidence_retains_real_durable_reservation(hosted):
    db, run, _, context, _, _ = hosted
    identity = reserve(db, context, 0.3, {'source': 'CONFIGURED_ESTIMATE'})
    usage = response_usage(wire([START, DELTA, STOP, START, STOP]), True)
    assert usage is None
    settle(db, identity, None, usage)
    assert task_usage(db, run.run_id)['uncertain']
    assert db.check_department_budget('dept-chat')['reserved_usd'] == pytest.approx(0.3)
    assert db.get_department_monthly_spend('dept-chat') == 0
