"""One mTLS controller stream paired to one independently attested local exec stream."""
import hashlib
import json
import secrets
import socket
import ssl
import time

from runtime.isolated_inference import LIMIT, request_for
from storage.runner_postgres import RunnerConflict
from .workload_input_identity import WorkloadInputProof, verify_workload


def peer(channel):
    if (not isinstance(channel,ssl.SSLSocket) or channel.context.verify_mode!=ssl.CERT_REQUIRED
            or channel.version() not in ('TLSv1.2','TLSv1.3') or not channel.getpeercert(binary_form=True)):
        raise RunnerConflict('Authenticated private relay required.')
    return 'sha256:'+hashlib.sha256(channel.getpeercert(binary_form=True)).hexdigest()


def _timeout(channel,deadline):
    remaining = deadline-time.time()
    if remaining<=0:
        raise RunnerConflict('Relay expired.')
    channel.settimeout(min(10,remaining))


def _read(channel,size,deadline):
    data = bytearray()
    while len(data)<size:
        _timeout(channel,deadline)
        chunk = channel.recv(min(65536,size-len(data)))
        if not chunk:
            raise RunnerConflict('Incomplete relay frame.')
        data.extend(chunk)
    return bytes(data)


def _send(channel,data,deadline):
    _timeout(channel,deadline)
    channel.sendall(data)


def _binding(proof,challenge):
    return hashlib.sha256(b'pilot-relay-v1\0'+challenge+proof.claim.message()+bytes.fromhex(proof.signature)).digest()


def confirm_stream(channel,proof,deadline):
    """Controller checks stream pairing before disclosing any private input."""
    challenge = secrets.token_bytes(32)
    _send(channel,challenge,deadline)
    if not secrets.compare_digest(_read(channel,32,deadline),_binding(proof,challenge)):
        raise RunnerConflict('Wrong relay workload.')


def forward(channel,local,*,proof,attester_key,receiver_id,relay_identity,controller_identity,
            input_sha256,current,exec_identity=None):
    """Consume both sockets. A trusted installation supplies and rechecks the exact exec descriptor."""
    with channel,local:
        if (peer(channel)!=controller_identity or not isinstance(local,socket.socket)
                or local.type!=socket.SOCK_STREAM or not callable(current) or channel is local):
            raise RunnerConflict('Invalid relay endpoints.')
        if exec_identity is None:
            if local.family!=getattr(socket,'AF_UNIX',None):
                raise RunnerConflict('Local exec descriptor required.')
        elif peer(local)!=exec_identity or exec_identity==controller_identity:
            raise RunnerConflict('Unexpected exec gateway.')
        proof = WorkloadInputProof.model_validate(proof)
        claim = proof.claim
        deadline = claim.expires_at

        def authorize():
            verify_workload(proof,attester_key,relay_identity,receiver_id,now=int(time.time()))
            if current(claim,local) is not True or time.time()>=deadline:
                raise RunnerConflict('Exec binding unavailable.')

        authorize()
        challenge = _read(channel,32,deadline)
        _send(channel,_binding(proof,challenge),deadline)
        header = _read(channel,4,deadline)
        size = int.from_bytes(header,'big')
        if not 0<size<=LIMIT:
            raise RunnerConflict('Invalid guest input length.')
        data = _read(channel,size,deadline)
        if hashlib.sha256(data).hexdigest()!=input_sha256:
            raise RunnerConflict('Unexpected guest input digest.')
        expected,_ = request_for(data)
        scope = json.loads(data)['scope']
        if any(scope[k]!=getattr(claim,k) for k in ('organization_id','installation_id','attempt_id')):
            raise RunnerConflict('Wrong guest input scope.')
        authorize()
        _send(local,header+data,deadline)
        notice = _read(local,len(expected)+1,deadline)
        if notice!=expected+b'\n':
            raise RunnerConflict('Unexpected guest notice.')
        authorize()
        _send(channel,notice,deadline)
        remaining = deadline-time.time()
        if remaining<=0:
            raise RunnerConflict('Relay expired.')
        channel.settimeout(min(300,remaining))
        if channel.recv(1)!=b'1':
            raise RunnerConflict('Missing broker acknowledgment.')
        authorize()
        _send(local,b'1',deadline)
