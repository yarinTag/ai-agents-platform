"""Drive the pinned native CLI and connector through the real private relay."""
import asyncio
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import ThreadingUnixStreamServer
from threading import Thread
from urllib.parse import urlsplit

from relay import Handler as Relay
from worker import CLI_VERSION, SDK_VERSION, run


ALIAS = 'mcp__platform__read_resource_fixture'
CAPABILITY = 'disposable-hosted-capability'
MODEL = 'claude-sonnet-4-6'
RESOURCE = 'release-notes'
READ_RESULT = 'Version 2.0 is ready.'


def frame(kind, **fields):
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **fields})}\n\n".encode()


def reply_stream(turn):
    message = {'id': f'msg_fixture_{turn}', 'type': 'message', 'role': 'assistant', 'model': MODEL,
               'content': [], 'stop_reason': None, 'stop_sequence': None,
               'usage': {'input_tokens': 8, 'output_tokens': 1, 'cache_creation_input_tokens': 0,
                         'cache_read_input_tokens': 0}}
    if turn == 1:
        block = {'type': 'tool_use', 'id': 'toolu_fixture_01', 'name': ALIAS, 'input': {}}
        delta = {'type': 'input_json_delta', 'partial_json': json.dumps({'resource_id': RESOURCE})}
    else:
        block = {'type': 'text', 'text': ''}
        delta = {'type': 'text_delta', 'text': READ_RESULT}
    return b''.join([
        frame('message_start', message=message),
        frame('content_block_start', index=0, content_block=block),
        frame('content_block_delta', index=0, delta=delta),
        frame('content_block_stop', index=0),
        frame('message_delta', delta={'stop_reason': 'tool_use' if turn == 1 else 'end_turn', 'stop_sequence': None},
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
                self.respond(reply_stream(len(self.server.turns)), 'text/event-stream')
        except (AssertionError, KeyError, ValueError) as error:
            self.server.errors.append(str(error))
            self.send_error(400, 'Fixture request differs from the expected contract')


async def probe():
    with ThreadingUnixStreamServer('/broker/broker.sock', FixtureBroker) as socket, \
            ThreadingHTTPServer(('127.0.0.1', 0), Relay) as relay:
        socket.paths, socket.turns, socket.errors = [], [], []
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
        finally:
            for server in (relay, socket):
                server.shutdown()
            for thread in threads:
                thread.join(timeout=3)
        print(f'Executed connector read through SDK {SDK_VERSION}, native CLI {CLI_VERSION} and private Unix relay.')


if __name__ == '__main__':
    asyncio.run(probe())
