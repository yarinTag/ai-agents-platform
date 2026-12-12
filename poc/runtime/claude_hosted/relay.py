"""Container-only HTTP -> private Unix-socket relay, with no external networking."""
import http.client
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 2_000_000
MAX_RESPONSE = 16_000_000


class UnixConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(150)
        self.sock.connect('/broker/broker.sock')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        connection = None
        streaming = False
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= MAX_BODY or self.headers.get('Transfer-Encoding'):
                raise ValueError('Invalid request.')
            connection = UnixConnection('broker', timeout=150)
            connection.request('POST', self.path, self.rfile.read(size), headers={
                'Content-Type': 'application/json', 'x-api-key': self.headers.get('x-api-key', ''),
                'Authorization': self.headers.get('Authorization', '')})
            response = connection.getresponse()
            mime = response.getheader('Content-Type', 'application/json')
            if response.status == 200 and mime.split(';', 1)[0].strip().lower() == 'text/event-stream':
                streaming = True
                self.close_connection = True
                self.connection.settimeout(15)
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Connection', 'close')
                self.end_headers()
                size = 0
                while chunk := response.read1(16_384):
                    size += len(chunk)
                    if size > MAX_RESPONSE:
                        raise ValueError('Response too large.')
                    self.wfile.write(chunk)
                    self.wfile.flush()
                return
            data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise ValueError('Response too large.')
            self.send_response(response.status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            if streaming:
                try:
                    self.wfile.write(b'\n\nevent: error\ndata: {"type":"error","error":{"type":"api_error","message":"Hosted relay ended."}}\n\n')
                    self.wfile.flush()
                except OSError:
                    pass
            else:
                self.send_error(502, 'Hosted broker unavailable')
        finally:
            if connection:
                connection.close()


if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', 8080), Handler).serve_forever()
