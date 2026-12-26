"""Exercise dual-stack packet policy only on the dedicated disposable kind cluster."""
import ipaddress
import json
import os
from copy import deepcopy
from pathlib import Path
import subprocess
import time
from urllib.parse import urlsplit
from uuid import uuid4

from governance.sandbox_manifests import build_sandbox_bundle
from governance.sandbox_profile import SandboxAttempt, SandboxProfile

_CLUSTER = 'ai56-network'
_CONTEXT = f'kind-{_CLUSTER}'
_IMAGE = ('docker.io/library/python@sha256:'
          '44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64')
_SERVER = """
import socket
with socket.socket(socket.AF_INET6) as listener:
    listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    listener.bind(('::', 8080))
    listener.listen()
    while True:
        connection, _ = listener.accept()
        with connection:
            connection.sendall(b'runner-network-probe')
"""
_PROBE = r"""
import ipaddress
import socket
import struct
import sys

mode, address = sys.argv[1:]
family = socket.AF_INET6 if ipaddress.ip_address(address).version == 6 else socket.AF_INET
try:
    if mode == 'tcp':
        with socket.socket(family) as client:
            client.settimeout(1.2)
            client.connect((address, 8080))
            with client.makefile('rb') as reader:
                assert reader.read() == b'runner-network-probe'
    else:
        query_id = 0x7811
        name = b'\x0akubernetes\x07default\x03svc\x07cluster\x05local\x00'
        query = struct.pack('!HHHHHH', query_id, 0x0100, 1, 0, 0, 0) + name + b'\x00\x01\x00\x01'
        with socket.socket(family, socket.SOCK_DGRAM) as client:
            client.settimeout(1.2)
            client.connect((address, 53))
            client.send(query)
            reply_id, flags, _, answer_count = struct.unpack('!HHHH', client.recv(4096)[:8])
            assert reply_id == query_id and flags & 0x8000 and not flags & 0x000F and answer_count
except TimeoutError:
    print('timeout')
except ConnectionRefusedError:
    print('refused')
else:
    print('allowed')
"""


def kubectl(*args, document=None, timeout=25, check=True):
    result = subprocess.run(
        ['kubectl', '--context', _CONTEXT, *args], text=True, capture_output=True,
        input=json.dumps(document) if document is not None else None, timeout=timeout, check=False,
    )
    if check and result.returncode:
        raise RuntimeError(f'kubectl {args[0]} failed: {result.stderr[-4000:]}')
    return result


def require_disposable_cluster():
    path = Path(os.environ.get('KUBECONFIG', ''))
    if (os.environ.get('RUNNER_CILIUM_DISPOSABLE_CLUSTER') != _CLUSTER
            or not path.is_absolute() or not path.is_file()):
        raise RuntimeError('Explicit disposable kind configuration required.')
    configuration = json.loads(kubectl('config', 'view', '--minify', '-o', 'json').stdout)
    server = urlsplit(configuration['clusters'][0]['cluster']['server'])
    if configuration['current-context'] != _CONTEXT or server.scheme != 'https' or server.hostname != '127.0.0.1':
        raise RuntimeError('The network test requires the dedicated loopback kind API.')


def apply(document):
    kubectl('apply', '-f', '-', document=document)


def read(*args):
    return json.loads(kubectl('get', *args, '-o', 'json').stdout)


def dual_stack(addresses):
    addresses = {ipaddress.ip_address(value).version: value for value in addresses}
    assert set(addresses) == {4, 6}, 'Expected both IPv4 and IPv6 addresses'
    return addresses


def start_probe(namespace, pod_template, node, service_account):
    spec = deepcopy(pod_template['spec'])
    spec['nodeSelector'] = {'kubernetes.io/hostname': node}
    spec['serviceAccountName'] = service_account
    spec['containers'][0]['command'] = ['python', '-I', '-c', _SERVER]
    apply({'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {
        **pod_template['metadata'], 'name': 'test-probe', 'namespace': namespace,
    }, 'spec': spec})


def probe(namespace, mode, address):
    result = kubectl('-n', namespace, 'exec', 'test-probe', '--', 'python', '-I', '-c', _PROBE, mode, address)
    outcome = result.stdout.strip()
    assert outcome in {'allowed', 'timeout', 'refused'}, f'Unexpected network probe output for {mode}/{address}'
    return outcome


def await_outcome(checks, expected):
    deadline = time.monotonic() + 50
    for namespace, mode, addresses in checks:
        for family, address in addresses.items():
            while probe(namespace, mode, address) != expected:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f'Expected {expected} for {namespace} {mode} IPv{family}')
                time.sleep(0.3)
            print(f'{namespace} {mode} IPv{family}: {expected}', flush=True)


def require_policy_admission(policy):
    path = Path(__file__).resolve().parents[1] / 'governance' / 'sandbox-network-admission.yaml'
    kubectl('apply', '-f', str(path))
    extra = {**policy, 'metadata': {**policy['metadata'], 'name': 'test-extra'}}
    deadline = time.monotonic() + 20
    while True:
        result = kubectl('create', '--dry-run=server', '-f', '-', document=extra, check=False)
        if result.returncode:
            assert 'Runner namespaces require the single deny-all' in result.stderr, result.stderr[-2000:]
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('The deny-all admission binding did not take effect.')
        time.sleep(0.3)


def main():
    require_disposable_cluster()
    profile = SandboxProfile(
        profile_id='test-cilium', revision=1, isolation='vm-isolated',
        runtime_class='cilium-fixture', kubernetes_minor='v1.35',
        image=_IMAGE, uid=1000, gid=1000, cpu_millis=250, memory_mib=256,
        runtime_cpu_overhead_millis=0, runtime_memory_overhead_mib=0,
        scratch_mib=16, deadline_seconds=300,
    )
    attempt = SandboxAttempt(organization_id='cilium-fixture', attempt_id=uuid4().hex,
                             profile_sha256=profile.fingerprint())
    sandbox, account, policy, _, job = build_sandbox_bundle(profile, attempt)
    runner = sandbox['metadata']['name']
    observer, peer = 'network-observer', 'network-peer'
    apply({'apiVersion': 'node.k8s.io/v1', 'kind': 'RuntimeClass',
           'metadata': {'name': profile.runtime_class}, 'handler': 'runc'})
    apply(sandbox)
    apply(account)
    for name in (observer, peer):
        apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': name}})
    template = job['spec']['template']
    start_probe(runner, template, f'{_CLUSTER}-worker', 'sandbox')
    start_probe(observer, template, f'{_CLUSTER}-worker', 'default')
    start_probe(peer, template, f'{_CLUSTER}-worker2', 'default')
    pod_ips = {}
    for namespace in (runner, observer, peer):
        kubectl('-n', namespace, 'wait', '--for=condition=Ready', 'pod/test-probe',
                '--timeout=100s', timeout=110)
        pod = read('-n', namespace, 'pod', 'test-probe')
        pod_ips[namespace] = dual_stack(item['ip'] for item in pod['status']['podIPs'])
    dns_ips = dual_stack(read('-n', 'kube-system', 'service', 'kube-dns')['spec']['clusterIPs'])
    sandbox_paths = ((runner, 'tcp', pod_ips[peer]), (peer, 'tcp', pod_ips[runner]), (runner, 'dns', dns_ips))
    controls = ((observer, 'tcp', pod_ips[peer]), (peer, 'tcp', pod_ips[observer]), (observer, 'dns', dns_ips))
    await_outcome((*sandbox_paths, *controls), 'allowed')
    require_policy_admission(policy)
    apply(policy)
    await_outcome(sandbox_paths, 'timeout')
    await_outcome(controls, 'allowed')


if __name__ == '__main__':
    main()
