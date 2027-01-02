"""Private, single-request mTLS transport for an operator-pinned tool-free model."""
import hashlib
import http.client
import ipaddress
import json
from pathlib import Path
import re
import socket
import ssl

from pydantic import Field
from workflows.runner_pilot import Strict, fingerprint, _strict


class Route(Strict):
    host: str = Field(min_length=3, max_length=253)
    ip: str
    port: int = Field(gt=0, le=65535)
    ca_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    server_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    client_sha256: str = Field(pattern='^[0-9a-f]{64}$')
    max_input_tokens: int = Field(gt=0, le=2**24)
    input_micros_per_million: int = Field(ge=0, le=10**12)
    output_micros_per_million: int = Field(ge=0, le=10**12)

    def cost(self, incoming, outgoing):
        return (incoming * self.input_micros_per_million +
                outgoing * self.output_micros_per_million + 999999) // 1000000

    def check(self, policy):
        ip = ipaddress.IPv4Address(self.ip)
        if (not any(ip in ipaddress.ip_network(net) for net in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
                or '.' not in self.host or not self.host[-1].isalpha()
                or not all(re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', s) for s in self.host.split('.'))
                or fingerprint(self.model_dump()) != policy.inference_sha256
                or self.cost(self.max_input_tokens, policy.max_output_tokens) > policy.max_request_micros):
            raise PermissionError('Unapproved inference route or cost.')


def response(raw, route, policy):
    if not 0 < len(raw) <= 524288:
        raise ValueError('Invalid response size.')
    value = _strict(raw.decode('utf8'))
    choice, = value['choices']
    msg = choice['message']
    usage = value['usage']
    incoming, outgoing = usage['prompt_tokens'], usage['completion_tokens']
    if (value['model'] != policy.model or choice['finish_reason'] not in ('stop','length')
            or set(msg) != {'role','content'} or msg['role'] != 'assistant'
            or not isinstance(msg['content'], str) or not msg['content'].strip()
            or '\x00' in msg['content'] or len(msg['content'].encode()) > 262144
            or type(incoming) is not int or not 0 < incoming <= route.max_input_tokens
            or type(outgoing) is not int or not 0 < outgoing <= policy.max_output_tokens
            or type(usage['total_tokens']) is not int or incoming + outgoing != usage['total_tokens']):
        raise ValueError('Invalid private inference response.')
    return msg['content'], dict(input_tokens=incoming, output_tokens=outgoing,
        charged_micros=route.cost(incoming, outgoing),
        status='COMPLETED' if choice['finish_reason'] == 'stop' else 'FAILED')


def client_context(route, ca, certificate, key):
    if not all(Path(p).is_absolute() and Path(p).is_file() for p in (ca, certificate, key)):
        raise PermissionError('Absolute operator credential paths required.')
    pem = Path(ca).read_bytes()
    if (hashlib.sha256(pem).hexdigest() != route.ca_sha256
            or hashlib.sha256(Path(certificate).read_bytes()).hexdigest() != route.client_sha256):
        raise PermissionError('Inference credential revision changed.')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.hostname_checks_common_name = False
    context.load_verify_locations(cadata=pem.decode('ascii'))
    context.load_cert_chain(certificate, key, password=lambda: b'')
    return context


def exchange(route, context, body, policy, authorize):
    route.check(policy)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(10)
        sock.connect((route.ip,route.port))
        with context.wrap_socket(sock,server_hostname=route.host) as peer:
            if hashlib.sha256(peer.getpeercert(binary_form=True)).hexdigest() != route.server_sha256:
                raise PermissionError('Inference peer changed.')
            authorize()
            peer.sendall((f'POST /v1/chat/completions HTTP/1.1\r\nHost: {route.host}:{route.port}\r\n'
                          f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n'
                          'Connection: close\r\n\r\n').encode() + body)
            with http.client.HTTPResponse(peer) as reply:
                reply.begin()
                if (reply.status != 200 or reply.getheader('Transfer-Encoding') is not None
                        or reply.getheader('Content-Encoding') is not None
                        or reply.headers.get_content_type() != 'application/json'
                        or not re.fullmatch('[1-9][0-9]{0,5}',reply.getheader('Content-Length',''))
                        or not 0 < reply.length <= 524288):
                    raise ValueError('Invalid inference framing.')
                return response(reply.read(),route,policy)
