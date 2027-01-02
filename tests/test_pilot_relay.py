"""Disposable mutually authenticated socket pairs, no provider, worker or cluster."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import base64
import hashlib
import socket
import ssl
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from runner.pilot_relay import confirm_stream, forward, peer, _read
from runner.workload_input_identity import sign_workload, WorkloadInputClaim
from runtime.isolated_inference import canonical, digest, request_for
from storage.runner_postgres import RunnerConflict
from tests.kubernetes_https_support import loopback_tls


@contextmanager
def pair(root,pool):
    root.mkdir()
    ca,cert,key = loopback_tls(root)
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for ctx in (server,client):
        ctx.load_cert_chain(cert,key)
        ctx.load_verify_locations(cadata=ca)
        ctx.verify_mode = ssl.CERT_REQUIRED
    left,right = socket.socketpair()
    with left,right:
        left.settimeout(5)
        right.settimeout(5)
        pending = pool.submit(server.wrap_socket,left,server_side=True)
        with client.wrap_socket(right,server_hostname='localhost') as a,pending.result(timeout=6) as b:
            yield a,b


def payload():
    scope = dict(organization_id='org',installation_id='site',attempt_id='a'*32,initiator_id='user',
                 agent_id='agent',environment_id='env',domain_id='domain',base_version=0,config_revision=1)
    cfg = canonical(dict(system_prompt='private',model='internal',tools=[],kind='task',max_output_tokens=5))
    sources = []
    for kind,data in [('task',b'private prompt'),('configuration',cfg)]:
        source = dict(resource_id='agent' if kind=='configuration' else 'task',classification=kind,
                      intended_use='isolated-inference',version=digest(data))
        sources.append(dict(source=source,state_type='opaque-data',trust_level='untrusted',size=len(data),
                            sha256=digest(data),content_base64=base64.b64encode(data).decode()))
    return canonical(dict(schema_version=1,scope=scope,base=None,sources=sources))


@pytest.mark.parametrize('mode',['valid','wrong-attempt','wrong-digest','revoked','bad-notice','bad-ack'])
def test_relay(tmp_path,mode):
    key = Ed25519PrivateKey.generate()
    deadline = int(time.time())+30
    data = payload()
    with (ThreadPoolExecutor(3) as pool,
          pair(tmp_path/'controller',pool) as (controller,upstream),
          pair(tmp_path/'exec',pool) as (guest,downstream)):
        identity = peer(controller)
        claim = WorkloadInputClaim(organization_id='org',installation_id='site',attempt_id='a'*32,
            receiver_id='receiver',plan_sha256='a'*64,namespace_uid='ns',job_uid='job',pod_name='pilot',
            pod_uid='pod',node_name='node',peer_sha256=hashlib.sha256(identity.encode()).hexdigest(),
            owner_epoch=1,recovery_epoch=1,start_operation_sha256='b'*64,issued_at=deadline-31,expires_at=deadline)
        proof = sign_workload(claim,key)
        calls = []

        def current(verified,stream):
            assert stream is downstream and verified==claim
            calls.append(True)
            return mode!='revoked' or len(calls)==1

        work = pool.submit(forward,upstream,downstream,proof=proof,attester_key=key.public_key(),
            receiver_id='receiver',relay_identity=identity,controller_identity=peer(upstream),
            input_sha256='0'*64 if mode=='wrong-digest' else digest(data),current=current,
            exec_identity=peer(downstream))
        if mode=='wrong-attempt':
            with pytest.raises(RunnerConflict,match='Wrong relay'):
                confirm_stream(controller,sign_workload(claim.model_copy(update={'attempt_id':'b'*32}),key),deadline)
            controller.close()
        else:
            confirm_stream(controller,proof,deadline)
            frame = len(data).to_bytes(4,'big')+data
            controller.sendall(frame)
            if mode not in ('wrong-digest','revoked'):
                assert _read(guest,len(frame),deadline)==frame
                notice = request_for(data)[0]+b'\n'
                guest.sendall(notice if mode!='bad-notice' else b'x'*len(notice))
                if mode!='bad-notice':
                    assert _read(controller,len(notice),deadline)==notice
                    controller.sendall(b'0' if mode=='bad-ack' else b'1')
        if mode=='valid':
            assert _read(guest,1,deadline)==b'1'
            assert work.result(timeout=5) is None
        else:
            with pytest.raises(RunnerConflict):
                work.result(timeout=5)
            assert guest.recv(1)==b''
