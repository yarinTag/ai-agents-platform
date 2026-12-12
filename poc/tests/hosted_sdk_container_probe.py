"""Drive the pinned native CLI and connector through the real private relay."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import ThreadingUnixStreamServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from relay import Handler as Relay
from session_wire import CHUNK_EVENT, END_EVENT, CheckpointReceiver
from worker import CLI_VERSION, SDK_VERSION, run


ALIAS = 'mcp__platform__read_resource_fixture'
CAPABILITY = 'disposable-hosted-capability'
MODEL = 'claude-sonnet-4-6'
RESOURCE = 'release-notes'
READ_RESULT = 'Version 2.0 is ready.'
FIRST_CHECKPOINT = 'Initial hosted note.'
RESUMED_CHECKPOINT = 'Updated hosted note.'


def frame(kind, **fields):
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **fields})}\n\n".encode()


def reply_stream(turn, *, connector):
    message = {'id': f'msg_fixture_{turn}', 'type': 'message', 'role': 'assistant', 'model': MODEL,
               'content': [], 'stop_reason': None, 'stop_sequence': None,
               'usage': {'input_tokens': 8, 'output_tokens': 1, 'cache_creation_input_tokens': 0,
                         'cache_read_input_tokens': 0}}
    tool_turn = connector and turn == 1
    if tool_turn:
        block = {'type': 'tool_use', 'id': 'toolu_fixture_01', 'name': ALIAS, 'input': {}}
        delta = {'type': 'input_json_delta', 'partial_json': json.dumps({'resource_id': RESOURCE})}
    else:
        block = {'type': 'text', 'text': ''}
        text = READ_RESULT if connector else FIRST_CHECKPOINT if turn == 1 else RESUMED_CHECKPOINT
        delta = {'type': 'text_delta', 'text': text}
    return b''.join([
        frame('message_start', message=message),
        frame('content_block_start', index=0, content_block=block),
        frame('content_block_delta', index=0, delta=delta),
        frame('content_block_stop', index=0),
        frame('message_delta', delta={'stop_reason': 'tool_use' if tool_turn else 'end_turn', 'stop_sequence': None},
              usage={'output_tokens': 4}),
        frame('message_stop'),
    ])


class FixtureBroker(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, data, mime='application/json'):
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        try:
            assert self.headers.get('x-api-key') == CAPABILITY or self.headers.get('Authorization') == f'Bearer {CAPABILITY}'
            payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            path = urlsplit(self.path).path
            self.server.paths.append(path)
            if path == '/authorize':
                assert payload == {'tool': ALIAS}, payload
                self.respond(b'{"allowed":true}')
            elif path == '/tools/call':
                assert payload == {'name': ALIAS, 'arguments': {'resource_id': RESOURCE}}, payload
                self.respond(json.dumps({'note': READ_RESULT}).encode())
            else:
                assert path == '/v1/messages', path
                self.server.turns.append(payload)
                self.respond(reply_stream(len(self.server.turns), connector=self.server.connector), 'text/event-stream')
        except (AssertionError, KeyError, ValueError) as error:
            self.server.errors.append(str(error))
            self.send_error(400, 'Fixture request differs from the expected contract')


async def collect_checkpoint(config, transcript=None):
    output = StringIO()
    with redirect_stdout(output):
        code = await asyncio.wait_for(run(config, transcript), timeout=45)
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert code == 0 and events[-1]['type'] == 'result'
    assert not events[-1]['is_error']
    session, = [event['session_id'].removeprefix('sdk_') for event in events
                if event.get('subtype') == 'hosted_session_started']
    receiver = CheckpointReceiver()
    for event in events:
        if event['type'] == CHUNK_EVENT:
            receiver.append(event)
    seal, = [event for event in events if event['type'] == END_EVENT]
    return session, receiver.finish(seal, session, CAPABILITY), events[-1]['result']


async def verify_resume(socket):
    config_dir = Path('/tmp/claude')
    if config_dir.exists():
        config_dir.rename('/tmp/connector-fixture-config')
    socket.connector = False
    socket.paths.clear()
    socket.turns.clear()
    initial = {'model': MODEL, 'system': 'Summarize the supplied release notes.',
               'prompt': 'Write an initial note.', 'tools': [], 'max_tokens': 256, 'checkpoint': True}
    identity, checkpoint, result = await collect_checkpoint(initial)
    assert result == FIRST_CHECKPOINT
    config_dir.rename('/tmp/initial-checkpoint-config')
    assert not config_dir.exists()
    continued = {**initial, 'prompt': 'Update the existing note.', 'resume_id': identity}
    resumed_id, resumed, result = await collect_checkpoint(continued, checkpoint)
    assert resumed_id == identity and len(resumed) > len(checkpoint) and resumed.startswith(checkpoint)
    assert result == RESUMED_CHECKPOINT
    assert socket.paths == ['/v1/messages', '/v1/messages'], socket.paths
    assert not socket.errors, socket.errors
    assert FIRST_CHECKPOINT in json.dumps(socket.turns[1]['messages'])
    print('Resumed the exact native session from its validated transcript in a fresh CLI configuration directory.')


async def probe():
    with ThreadingUnixStreamServer('/broker/broker.sock', FixtureBroker) as socket, \
            ThreadingHTTPServer(('127.0.0.1', 0), Relay) as relay:
        socket.paths, socket.turns, socket.errors = [], [], []
        socket.connector = True
        os.environ.update(ANTHROPIC_BASE_URL=f'http://127.0.0.1:{relay.server_port}',
                          ANTHROPIC_API_KEY=CAPABILITY, ANTHROPIC_AUTH_TOKEN='',
                          CLAUDE_CODE_OAUTH_TOKEN='', CLAUDE_CONFIG_DIR='/tmp/claude')
        threads = [Thread(target=server.serve_forever, daemon=True) for server in (socket, relay)]
        for thread in threads:
            thread.start()
        inventory = [{'name': ALIAS, 'description': 'Read one release note.', 'input_schema': {
            'type': 'object', 'properties': {'resource_id': {'type': 'string', 'enum': [RESOURCE]}},
            'required': ['resource_id'], 'additionalProperties': False,
        }}]
        try:
            result = await asyncio.wait_for(run({
                'model': MODEL, 'system': 'Use only the provided release-note tool.',
                'prompt': 'Read and summarize the release note.', 'tools': [ALIAS],
                'connector_tools': inventory, 'max_tokens': 256,
            }), timeout=45)
            assert not socket.errors, socket.errors
            assert result == 0
            assert socket.paths == ['/v1/messages', '/authorize', '/tools/call', '/v1/messages'], socket.paths
            first, second = socket.turns
            names = {tool.get('name') for tool in first['tools']}
            assert ALIAS in names and not {'Read', 'Bash', 'Edit'}.intersection(names), names
            assert any(block.get('type') == 'tool_result' and block.get('tool_use_id') == 'toolu_fixture_01'
                       and READ_RESULT in json.dumps(block)
                       for message in second['messages'] if isinstance(message.get('content'), list)
                       for block in message['content'])
            print(f'Executed connector read through SDK {SDK_VERSION}, native CLI {CLI_VERSION} and private Unix relay.')
            await verify_resume(socket)
        finally:
            for server in (relay, socket):
                server.shutdown()
            for thread in threads:
                thread.join(timeout=3)


if __name__ == '__main__':
    asyncio.run(probe())
