"""Boot the restricted Runner Job template on the disposable Kata-enabled kind node."""
import json
import os
from pathlib import Path
import subprocess
import time
from copy import deepcopy
from urllib.parse import urlsplit
from uuid import uuid4

from governance.sandbox_manifests import build_sandbox_bundle
from governance.sandbox_profile import SandboxAttempt, SandboxProfile
from poc.tests.runner_cilium_acceptance import _PROBE, _SERVER, dual_stack

CLUSTER = 'ai56-kata'
NODE = f'{CLUSTER}-control-plane'
CONTEXT = f'kind-{CLUSTER}'
RUNTIME = 'kata-qemu-ci'
NODE_TOLERATION = {'key': 'node-role.kubernetes.io/control-plane', 'operator': 'Exists', 'effect': 'NoSchedule'}
IMAGE = ('docker.io/library/python@sha256:'
         '44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64')
GUEST_PROBE = """import json, os, pathlib, sys
print(json.dumps({
    'attempt': sys.argv[1],
    'kernel': os.uname().release,
    'boot': pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
    'uid': os.getuid(),
}), flush=True)
""" + _SERVER


def command(*args, document=None, timeout=25):
    result = subprocess.run(args, input=json.dumps(document) if document is not None else None,
                            capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(f'{args[0]} failed: {result.stderr[-3000:]}')
    return result.stdout.strip()


def kubectl(*args, **kwargs):
    return command('kubectl', '--context', CONTEXT, *args, **kwargs)


def node(*args):
    return command('docker', 'exec', NODE, *args)


def qemu_processes():
    return set(node('sh', '-c', r'''
        for entry in /proc/[0-9]*/exe; do
            target=$(readlink "$entry") || continue
            case "$target" in
                */qemu-system-x86_64*) echo "$entry" ;;
            esac
        done
    ''').splitlines())


def wait_for(predicate, message, *, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.25)
    raise AssertionError(message)


def start_job(job):
    admitted = json.loads(kubectl('create', '-f', '-', '-o', 'json', document=job))
    assert admitted['spec']['template']['spec']['runtimeClassName'] == RUNTIME
    return wait_for_job_pod(admitted['metadata']['namespace'], admitted['metadata']['uid'])


def wait_for_job_pod(namespace, uid):
    def owned_pods():
        selected = kubectl('-n', namespace, 'get', 'pod', '-l',
                           f'batch.kubernetes.io/controller-uid={uid}', '-o', 'json')
        return json.loads(selected)['items']

    pending, = wait_for(owned_pods, 'The Runner Job controller did not create its Pod.')
    pod_ref = f"pod/{pending['metadata']['name']}"
    kubectl('-n', namespace, 'wait', '--for=condition=Ready', pod_ref, '--timeout=150s', timeout=165)
    pod = json.loads(kubectl('-n', namespace, 'get', pod_ref, '-o', 'json'))
    owner, = pod['metadata']['ownerReferences']
    assert owner['uid'] == uid and owner['kind'] == 'Job' and owner['controller'] is True
    assert pod['spec']['runtimeClassName'] == RUNTIME and pod['spec']['nodeName'] == NODE
    return pod


def delete_job(namespace):
    kubectl('-n', namespace, 'delete', 'job', 'agent', '--cascade=foreground', '--wait=true',
            '--timeout=60s', timeout=70)
    wait_for(lambda: not qemu_processes(), 'The Kata VM was still present after Job deletion.')


def start_peer(template, namespace, hostname):
    spec = deepcopy(template['spec'])
    del spec['runtimeClassName']
    spec['serviceAccountName'] = 'default'
    spec['nodeSelector'] = {'kubernetes.io/hostname': hostname}
    if hostname == NODE:
        spec['tolerations'] = [NODE_TOLERATION]
    spec['containers'][0]['command'] = ['python', '-I', '-c', _SERVER]
    kubectl('create', '-f', '-', document={
        'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': 'peer', 'namespace': namespace},
        'spec': spec,
    })
    kubectl('-n', namespace, 'wait', '--for=condition=Ready', 'pod/peer', '--timeout=100s', timeout=110)
    return json.loads(kubectl('-n', namespace, 'get', 'pod/peer', '-o', 'json'))


def network_paths(guest, peer, dns):
    guest_ips, peer_ips = [dual_stack(item['ip'] for item in pod['status']['podIPs']) for pod in (guest, peer)]
    return (('egress', guest, 'tcp', peer_ips), ('ingress', peer, 'tcp', guest_ips),
            ('DNS', guest, 'dns', dns))


def verify_paths(paths, expected):
    for direction, origin, mode, addresses in paths:
        metadata = origin['metadata']
        for family, address in addresses.items():
            def observed():
                outcome = kubectl('-n', metadata['namespace'], 'exec', metadata['name'], '--',
                                  'python', '-I', '-c', _PROBE, mode, address)
                assert outcome in ('allowed', 'timeout', 'refused'), outcome
                return outcome == expected

            wait_for(observed, f'Expected {expected} for {direction} IPv{family}.', timeout=25)
            print(f"{metadata['namespace']} {direction} IPv{family}: {expected}", flush=True)


def require_disposable_cluster():
    kubeconfig = Path(os.environ['KUBECONFIG'])
    if (os.environ.get('RUNNER_KATA_DISPOSABLE_CLUSTER') != CLUSTER or not kubeconfig.is_absolute()
            or not kubeconfig.is_file() or kubectl('config', 'current-context') != CONTEXT):
        raise RuntimeError('Explicit disposable Kata cluster configuration is required.')
    config = json.loads(kubectl('config', 'view', '--minify', '-o', 'json'))
    server = urlsplit(config['clusters'][0]['cluster']['server'])
    if server.scheme != 'https' or server.hostname not in {'127.0.0.1', '::1', 'localhost'}:
        raise RuntimeError('The disposable cluster API must use loopback HTTPS.')


def main():
    require_disposable_cluster()
    assert not qemu_processes(), 'The isolated node already has a QEMU process.'
    host_kernel = node('uname', '-r')
    host_boot = node('cat', '/proc/sys/kernel/random/boot_id')
    kubectl('create', '-f', '-', document={
        'apiVersion': 'node.k8s.io/v1', 'kind': 'RuntimeClass', 'metadata': {'name': RUNTIME},
        'handler': RUNTIME, 'overhead': {'podFixed': {'cpu': '100m', 'memory': '64Mi'}},
        'scheduling': {'nodeSelector': {'kubernetes.io/hostname': NODE}, 'tolerations': [NODE_TOLERATION]},
    })
    profile = SandboxProfile(
        profile_id='ci-kata', revision=1, isolation='vm-isolated', runtime_class=RUNTIME,
        kubernetes_minor='v1.35', image=IMAGE, uid=1000, gid=1000, cpu_millis=500,
        memory_mib=512, scratch_mib=32, runtime_cpu_overhead_millis=100,
        runtime_memory_overhead_mib=64, deadline_seconds=240,
    )
    attempt = SandboxAttempt(organization_id='isolated-ci', attempt_id=uuid4().hex,
                             profile_sha256=profile.fingerprint())
    namespace, *guards, job = build_sandbox_bundle(profile, attempt)
    name = namespace['metadata']['name']
    job['spec']['template']['spec']['containers'][0]['command'] = [
        'python', '-I', '-u', '-c', GUEST_PROBE, attempt.attempt_id,
    ]
    baseline_namespace = 'kata-allow-control'
    peer_namespace = 'kata-network-peer'
    for control in (baseline_namespace, peer_namespace):
        kubectl('create', 'namespace', control)
    template = job['spec']['template']
    dns = dual_stack(json.loads(kubectl('-n', 'kube-system', 'get', 'service/kube-dns', '-o', 'json'))['spec']['clusterIPs'])
    peer = start_peer(template, peer_namespace, f'{CLUSTER}-worker')
    observer = start_peer(template, baseline_namespace, NODE)
    allowed_job = deepcopy(job)
    allowed_job['metadata']['namespace'] = baseline_namespace
    allowed_job['spec']['template']['spec']['serviceAccountName'] = 'default'
    control = start_job(allowed_job)
    verify_paths(network_paths(control, peer, dns), 'allowed')
    delete_job(baseline_namespace)

    kubectl('create', '-f', '-', document=namespace)
    try:
        for document in guards:
            kubectl('create', '-f', '-', document=document)
        pod = start_job(job)
        pod_ref = f"pod/{pod['metadata']['name']}"
        guest = json.loads(wait_for(lambda: kubectl('-n', name, 'logs', pod_ref), 'The guest did not report its identity.'))
        assert guest['attempt'] == attempt.attempt_id and guest['uid'] == 1000
        assert guest['kernel'] and guest['kernel'] != host_kernel
        assert guest['boot'] and guest['boot'] != host_boot
        vm, = wait_for(qemu_processes, 'Expected exactly one observable QEMU VM.')
        assert vm in qemu_processes()
        verify_paths(network_paths(pod, peer, dns), 'timeout')
        verify_paths(network_paths(observer, peer, dns), 'allowed')
        delete_job(name)
        assert not kubectl('-n', name, 'get', 'pod', pod['metadata']['name'], '--ignore-not-found', '-o', 'name')
        print('Runner Job used a distinct Kata guest kernel and boot ID; its owned Pod and QEMU process were removed.')
    except Exception:
        print(kubectl('-n', name, 'get', 'events', '--request-timeout=10s'))
        print(kubectl('-n', name, 'get', 'pods', '-o', 'wide', '--request-timeout=10s'))
        raise
    finally:
        kubectl('delete', 'namespace', name, '--wait=true', '--timeout=60s', timeout=70)


if __name__ == '__main__':
    main()
