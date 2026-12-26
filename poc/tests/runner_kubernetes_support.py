"""Real disposable kind API fixtures. Explicit configuration only; no platform DB."""
import base64
import json
import os
import ssl
import time
import uuid
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
import yaml

from governance.sandbox_manifests import build_sandbox_bundle
from runner.kubernetes_api import KubernetesCleanupApi
from runner.kubernetes_cleanup import resource_path
from runner.kubernetes_protocol import bind_manifest
from runner.models import OwnedResource
from runner.profile_admission import build_profile_admission, build_runtimeclass_protection
from storage.runner_postgres_cleanup import PostgresRunnerCleanup
from poc.tests.test_runner_postgres import plan

_DEADLINE_FIXTURE_IMAGE = ('docker.io/library/python@sha256:'
                          '44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64')


@pytest.fixture(scope='session')
def cluster(tmp_path_factory):
    required = os.environ.get('RUNNER_TEST_REQUIRE_KUBERNETES') == '1'
    configured = os.environ.get('RUNNER_TEST_KUBECONFIG')
    if not configured:
        if required:
            pytest.fail('Required disposable Kubernetes configuration missing.')
        pytest.skip('Explicit disposable Kubernetes configuration required.')
    if os.environ.get('RUNNER_TEST_DISPOSABLE_CLUSTER') != 'ai56-cleanup':
        pytest.fail('Explicit disposable cluster acknowledgement required.')
    path = Path(configured)
    assert path.is_absolute() and path.is_file()
    config = yaml.safe_load(path.read_text())
    assert config['current-context'] == 'kind-ai56-cleanup'
    context = next(item['context'] for item in config['contexts'] if item['name'] == 'kind-ai56-cleanup')
    definition = next(item['cluster'] for item in config['clusters'] if item['name'] == context['cluster'])
    user = next(item['user'] for item in config['users'] if item['name'] == context['user'])
    server = definition['server']
    assert urlsplit(server).hostname in {'127.0.0.1', '::1', 'localhost'}
    assert not definition.get('insecure-skip-tls-verify') and not user.get('exec')
    root = tmp_path_factory.mktemp('private-kind-api')
    for filename, encoded in [('ca.pem', definition['certificate-authority-data']),
                              ('client.pem', user['client-certificate-data']),
                              ('client.key', user['client-key-data'])]:
        target = root / filename
        target.write_bytes(base64.b64decode(encoded, validate=True))
        target.chmod(0o600)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(cafile=root / 'ca.pem')
    tls.load_cert_chain(root / 'client.pem', root / 'client.key')
    with httpx.Client(base_url=server, verify=tls, trust_env=False, follow_redirects=False,
                      timeout=10) as admin:
        yield SimpleNamespace(admin=admin, server=server, ca_file=str(root / 'ca.pem'))


def create(admin, path, document):
    response = admin.post(path, json=document)
    response.raise_for_status()
    return response.json()


def delete(admin, path, uid):
    response = admin.request('DELETE', path, json={
        'apiVersion': 'v1', 'kind': 'DeleteOptions', 'preconditions': {'uid': uid},
        'propagationPolicy': 'Foreground',
    })
    assert response.status_code in {200, 202, 404}
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        observed = admin.get(path)
        if observed.status_code == 404:
            return
        observed.raise_for_status()
        time.sleep(0.1)
    pytest.fail('Disposable resource deletion did not settle in time.')


def wait_job_delete_denied(admin, namespace):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        review = create(admin, '/apis/authorization.k8s.io/v1/subjectaccessreviews', {
            'apiVersion': 'authorization.k8s.io/v1', 'kind': 'SubjectAccessReview',
            'spec': {'user': f'system:serviceaccount:{namespace}:cleanup',
                     'groups': ['system:serviceaccounts', f'system:serviceaccounts:{namespace}',
                                'system:authenticated'],
                     'resourceAttributes': {'namespace': namespace, 'verb': 'delete',
                                            'group': 'batch', 'resource': 'jobs', 'name': 'agent'}}})
        if not review['status']['allowed']:
            return
        time.sleep(0.1)
    pytest.fail('Disposable RBAC revocation did not become effective.')


def install_admission_policy(admin, cleanup, manifest_name):
    manifest = Path(__file__).resolve().parents[1] / 'governance' / manifest_name
    policy, binding = yaml.safe_load_all(manifest.read_text(encoding='utf-8'))
    _install_admission_bundle(admin, cleanup, policy, binding)


def _install_admission_bundle(admin, cleanup, policy, binding):
    for collection, resource in (('validatingadmissionpolicies', policy),
                                 ('validatingadmissionpolicybindings', binding)):
        path = f'/apis/admissionregistration.k8s.io/v1/{collection}'
        response = admin.post(path, json=resource)
        assert response.status_code == 201, response.text
        result = response.json()
        cleanup.callback(delete, admin, f"{path}/{result['metadata']['name']}", result['metadata']['uid'])


def verify_profile_admission(admin, cleanup, profiles, plan, job):
    _install_admission_bundle(admin, cleanup, *build_profile_admission(profiles))
    name = job['metadata']['namespace']
    jobs = f'/apis/batch/v1/namespaces/{name}/jobs?dryRun=All'
    changed = deepcopy(job)
    changed['spec']['template']['spec']['containers'][0]['image'] = 'registry.invalid/ci@sha256:' + 'b' * 64
    deadline = time.monotonic() + 20
    while True:
        response = admin.post(jobs, json=changed)
        if response.status_code != 201:
            break
        if time.monotonic() >= deadline:
            pytest.fail('Runner profile admission did not become effective.')
        time.sleep(0.2)
    _assert_profile_denied(response)
    changed = deepcopy(job)
    changed['spec']['template']['spec']['runtimeClassName'] = 'unapproved-class'
    _assert_profile_denied(admin.post(jobs, json=changed))
    changed = deepcopy(job)
    changed['metadata']['annotations']['platform.ai/profile-sha256'] = 'a' * 64
    _assert_profile_denied(admin.post(jobs, json=changed))

    template = deepcopy(job['spec']['template'])
    container, = template['spec']['containers']
    container['resources']['requests']['memory'] = str(plan.profile.memory_mib * 1024 ** 2)
    pods = f'/api/v1/namespaces/{name}/pods?dryRun=All'
    pod = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {
        **template['metadata'], 'name': 'profile-probe',
    }, 'spec': template['spec']}
    assert create(admin, pods, pod)['metadata']['name'] == 'profile-probe'
    container['resources']['requests']['cpu'] = '100m'
    _assert_profile_denied(admin.post(pods, json=pod))


def _assert_profile_denied(response):
    assert response.status_code == 403, response.text
    assert 'Runner workload must match the installation-approved profile' in response.json()['message']


def verify_runtimeclass_protection(admin, profiles, runtime):
    path = f"/apis/node.k8s.io/v1/runtimeclasses/{runtime['metadata']['name']}"
    headers = {'Content-Type': 'application/merge-patch+json'}
    selector = {'scheduling': {'nodeSelector': {'test.platform.ai/runner': 'changed'}}}
    with ExitStack() as protection:
        _install_admission_bundle(admin, protection, *build_runtimeclass_protection(profiles))
        deadline = time.monotonic() + 20
        while True:
            response = admin.patch(f'{path}?dryRun=All', json=selector, headers=headers)
            if response.status_code != 200:
                break
            if time.monotonic() >= deadline:
                pytest.fail('Runner RuntimeClass protection did not become effective.')
            time.sleep(0.2)
        _assert_runtimeclass_protected(response)
        response = admin.patch(f'{path}?dryRun=All', json={'overhead': {'podFixed': {'cpu': '1m'}}},
                               headers=headers)
        _assert_runtimeclass_protected(response)
        response = admin.request('DELETE', f'{path}?dryRun=All', json={
            'apiVersion': 'v1', 'kind': 'DeleteOptions',
            'preconditions': {'uid': runtime['metadata']['uid']},
        })
        _assert_runtimeclass_protected(response)
        response = admin.patch(path, json={'metadata': {'labels': {'test.platform.ai/fixture': 'allowed'}}},
                               headers=headers)
        assert response.status_code == 200, response.text

    # Admission caches can lag the deletion of the binding. Wait before teardown.
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        response = admin.patch(f'{path}?dryRun=All', json=selector, headers=headers)
        if response.status_code == 200:
            return
        _assert_runtimeclass_protected(response)
        time.sleep(0.2)
    pytest.fail('Runner RuntimeClass protection did not detach for teardown.')


def _assert_runtimeclass_protected(response):
    assert response.status_code == 403, response.text
    assert 'Installed Runner RuntimeClasses cannot be replaced' in response.json()['message'], response.text


def _fixture_job_owner():
    return {'apiVersion': 'batch/v1', 'kind': 'Job', 'name': 'agent',
            'uid': str(uuid.uuid4()), 'controller': True}


def _assert_direct_pod_denied(admin, pod, pods_path):
    namespace = pods_path.split('/')[4]
    rbac = f'/apis/rbac.authorization.k8s.io/v1/namespaces/{namespace}'
    user = 'pod-writer-' + uuid.uuid4().hex
    create(admin, f'{rbac}/roles', {
        'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': {'name': user},
        'rules': [{'apiGroups': [''], 'resources': ['pods'], 'verbs': ['create']}],
    })
    create(admin, f'{rbac}/rolebindings', {
        'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'RoleBinding', 'metadata': {'name': user},
        'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': user},
        'subjects': [{'kind': 'User', 'name': user}],
    })
    deadline = time.monotonic() + 20
    while True:
        response = admin.post(f'{pods_path}?dryRun=All', json=pod, headers={'Impersonate-User': user})
        if (response.status_code == 403 and
                'Runner Pods require a trusted Job controller and immutable Job owner' in response.json()['message']):
            return
        if time.monotonic() >= deadline or response.status_code != 403:
            pytest.fail(f'Unexpected direct Pod admission response: {response.text}')
        time.sleep(0.2)


def _verify_pod_isolation_admission(admin, cleanup, pods_path, template):
    install_admission_policy(admin, cleanup, 'sandbox-pod-isolation-admission.yaml')
    pod = {'apiVersion': 'v1', 'kind': 'Pod',
           'metadata': {**template['metadata'], 'name': 'isolation-probe',
                        'ownerReferences': [_fixture_job_owner()]}, 'spec': template['spec']}
    changed = deepcopy(pod)
    changed['spec']['containers'][0]['command'] = ['/unused']
    deadline = time.monotonic() + 20
    while True:
        response = admin.post(f'{pods_path}?dryRun=All', json=changed)
        if response.status_code != 201:
            break
        if time.monotonic() >= deadline:
            pytest.fail('Runner Pod isolation admission did not become effective.')
        time.sleep(0.2)
    assert response.status_code == 403, response.text
    assert 'Runner containers require the pinned entrypoint and fixed environment' in response.json()['message']
    assert create(admin, f'{pods_path}?dryRun=All', pod)['metadata']['name'] == 'isolation-probe'
    _assert_direct_pod_denied(admin, pod, pods_path)
    changed = deepcopy(pod)
    del changed['metadata']['ownerReferences']
    response = admin.post(f'{pods_path}?dryRun=All', json=changed)
    assert response.status_code == 403 and 'immutable Job owner' in response.json()['message']
    changed = deepcopy(pod)
    del changed['spec']['activeDeadlineSeconds']
    response = admin.post(f'{pods_path}?dryRun=All', json=changed)
    assert response.status_code == 403, response.text
    assert any(message in response.json()['message'] for message in (
        'Runner Pods require their fixed bounded active deadline',
        'Runner workload must match the installation-approved profile',
    )), response.text

    changed = deepcopy(pod)
    changed['spec']['containers'][0]['env'].append({'name': 'FIXTURE', 'value': 'changed'})
    response = admin.post(f'{pods_path}?dryRun=All', json=changed)
    assert response.status_code == 403, response.text
    assert 'Runner containers require the pinned entrypoint and fixed environment' in response.json()['message']
    changed = deepcopy(pod)
    changed['spec']['containers'][0]['volumeMounts'][0]['mountPath'] = '/elsewhere'
    response = admin.post(f'{pods_path}?dryRun=All', json=changed)
    assert response.status_code == 403, response.text
    assert 'Runner containers require restricted security settings and a single memory scratch mount' in response.json()['message'], response.text
    changed = deepcopy(pod)
    changed['spec']['securityContext']['supplementalGroups'] = [1000]
    response = admin.post(f'{pods_path}?dryRun=All', json=changed)
    assert response.status_code == 403, response.text
    assert 'Runner Pods require the bound Pod security context' in response.json()['message'], response.text
    changed = deepcopy(pod)
    changed['spec']['hostAliases'] = [{'ip': '127.0.0.1', 'hostnames': ['fixture.local']}]
    response = admin.post(f'{pods_path}?dryRun=All', json=changed)
    assert response.status_code == 403, response.text
    assert 'Runner Pods require the bound Pod security context' in response.json()['message'], response.text
    for placement in ({'nodeName': 'caller-selected-node'}, {'schedulerName': 'custom-scheduler'}):
        changed = deepcopy(pod)
        changed['spec'].update(placement)
        response = admin.post(f'{pods_path}?dryRun=All', json=changed)
        assert response.status_code == 403, response.text
        assert 'Runner Pods require default scheduling without a caller-selected node' in response.json()['message'], response.text


def verify_pod_deadline_admission(admin, cleanup, plan, job):
    install_admission_policy(admin, cleanup, 'sandbox-pod-admission.yaml')
    now = int(time.time())
    expired = plan.model_copy(update={
        'attempt': plan.attempt.model_copy(update={'attempt_id': uuid.uuid4().hex}),
        'requested_at': now - 120, 'deadline_at': now - 60,
    })
    namespace, account, _, _, expired_job = build_sandbox_bundle(expired.profile, expired.attempt)
    created = create(admin, '/api/v1/namespaces', bind_manifest(namespace, expired))
    name, uid = created['metadata']['name'], created['metadata']['uid']
    expired_path = f'/api/v1/namespaces/{name}'
    cleanup.callback(delete, admin, expired_path, uid)
    create(admin, f'{expired_path}/serviceaccounts', account)
    template = bind_manifest(expired_job, expired, uid)['spec']['template']
    expired_pod = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {
        **template['metadata'], 'name': 'expired-attempt', 'creationTimestamp': '1970-01-02T00:00:00Z',
        'ownerReferences': [_fixture_job_owner()],
    }, 'spec': template['spec']}
    deadline = time.monotonic() + 20
    while True:
        response = admin.post(f'{expired_path}/pods?dryRun=All', json=expired_pod)
        if response.status_code != 201:
            break
        if time.monotonic() >= deadline:
            pytest.fail('Runner Pod deadline admission did not become effective.')
        time.sleep(0.2)
    assert response.status_code == 403, response.text
    assert 'Runner Pod creation requires an unexpired attempt' in response.json()['message']
    del expired_pod['metadata']['annotations']['platform.ai/namespace-uid']
    response = admin.post(f'{expired_path}/pods?dryRun=All', json=expired_pod)
    assert response.status_code == 403, response.text
    assert 'Runner Pod does not match the current namespace' in response.json()['message']
    eligible = admin.get('/api/v1/nodes', params={'labelSelector': 'test.platform.ai/runner=prerequisite-fixture'})
    eligible.raise_for_status()
    assert eligible.json()['items'] == []
    name = job['metadata']['namespace']
    pods_path = f'/api/v1/namespaces/{name}/pods'
    _verify_pod_isolation_admission(admin, cleanup, pods_path, job['spec']['template'])
    job['spec']['activeDeadlineSeconds'] = 60
    admitted = create(admin, f'/apis/batch/v1/namespaces/{name}/jobs', job)
    deadline = time.monotonic() + 40
    while True:
        response = admin.get(pods_path)
        response.raise_for_status()
        pods = response.json()['items']
        if pods:
            break
        if time.monotonic() >= deadline:
            pytest.fail('Job controller did not create the unschedulable Runner Pod.')
        time.sleep(0.2)
    pod, = pods
    owner, = pod['metadata']['ownerReferences']
    assert owner['uid'] == admitted['metadata']['uid'] and owner['controller'] is True
    assert pod['spec']['activeDeadlineSeconds'] == plan.profile.deadline_seconds
    for key, value in job['spec']['template']['metadata']['annotations'].items():
        assert pod['metadata']['annotations'][key] == value
    assert pod['spec']['nodeSelector']['test.platform.ai/runner'] == 'prerequisite-fixture'
    assert not pod['spec'].get('nodeName')
    agent, = pod['spec']['containers']
    path = f"{pods_path}/{pod['metadata']['name']}"
    changed_owner = {**owner, 'uid': str(uuid.uuid4())}
    response = admin.patch(f'{path}?dryRun=All',
                           json={'metadata': {'ownerReferences': [changed_owner]}},
                           headers={'Content-Type': 'application/merge-patch+json'})
    assert response.status_code == 403 and 'immutable Job owner' in response.json()['message'], response.text
    response = admin.patch(f'{path}/resize?dryRun=All', json={'spec': {'containers': [{
        'name': 'agent', 'resources': {'requests': {'cpu': '100m'}, 'limits': {'cpu': '100m'}},
    }]}}, headers={'Content-Type': 'application/strategic-merge-patch+json'})
    _assert_profile_denied(response)
    response = admin.patch(f'{path}?dryRun=All', json={'spec': {'containers': [{
        'name': 'agent', 'image': 'registry.invalid/worker@sha256:' + 'b' * 64,
    }]}}, headers={'Content-Type': 'application/strategic-merge-patch+json'})
    assert response.status_code == 403, response.text
    assert any(message in response.json()['message'] for message in (
        'Runner containers require the pinned entrypoint and fixed environment',
        'Runner workload must match the installation-approved profile',
    )), response.text
    response = admin.patch(f'{path}/ephemeralcontainers?dryRun=All',
                           json={'spec': {'ephemeralContainers': [{
                               'name': 'debug', 'image': agent['image'], 'securityContext': agent['securityContext'],
                           }]}}, headers={'Content-Type': 'application/merge-patch+json'})
    assert response.status_code == 403, response.text
    assert 'Runner Pods do not allow ephemeral containers' in response.json()['message']
    return admitted


@pytest.fixture
def kube_case(cluster, journal, request):
    variant = getattr(request, 'param', None)
    running = variant == 'running-deadline'
    configured = plan(attempt=uuid.uuid4().hex)
    admin = cluster.admin
    runtime = None
    runtime_classes = '/apis/node.k8s.io/v1/runtimeclasses'
    if running:
        profile = configured.profile.model_copy(update={
            'image': _DEADLINE_FIXTURE_IMAGE, 'runtime_class': f'deadline-{configured.attempt.attempt_id}',
        })
        configured = configured.model_copy(update={
            'profile': profile,
            'attempt': configured.attempt.model_copy(update={'profile_sha256': profile.fingerprint()}),
        })
    manifests = build_sandbox_bundle(configured.profile, configured.attempt)
    namespace = manifests[0]['metadata']['name']
    receipts = []
    role_name = 'cleanup-' + uuid.uuid4().hex
    cluster_binding = None
    client = None
    created_namespace = None
    try:
        if running:
            runtime = create(admin, runtime_classes, {
                'apiVersion': 'node.k8s.io/v1', 'kind': 'RuntimeClass',
                'metadata': {'name': configured.profile.runtime_class}, 'handler': 'runc',
            })
            with journal.transaction('org-a') as cursor:
                now = journal.now(cursor)
            configured = configured.model_copy(update={'requested_at': now, 'deadline_at': now + 55})
            bind_manifest(manifests[0], configured)
        created_namespace = create(admin, '/api/v1/namespaces', manifests[0])
        for manifest in manifests:
            if manifest['kind'] == 'Namespace':
                result = created_namespace
            else:
                resource = OwnedResource(kind=manifest['kind'], name=manifest['metadata']['name'], uid='fixture')
                endpoint = resource_path(namespace, resource).rsplit('/', 1)[0]
                if running:
                    bind_manifest(manifest, configured, created_namespace['metadata']['uid'])
                if manifest['kind'] == 'Job' and running:
                    # Keep the native relative deadline longer than this fixture's
                    # absolute deadline so we can observe the controller's Stop.
                    manifest['spec']['template']['spec']['containers'][0]['command'] = [
                        'python', '-I', '-c',
                        'import signal, sys, time; '
                        'signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); time.sleep(300)',
                    ]
                elif manifest['kind'] == 'Job':
                    manifest['spec']['suspend'] = True
                result = create(admin, endpoint, manifest)
            receipts.append(OwnedResource(kind=result['kind'], name=result['metadata']['name'],
                                          uid=result['metadata']['uid']))
        create(admin, f'/api/v1/namespaces/{namespace}/serviceaccounts', {
            'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {'name': 'cleanup'}})
        create(admin, '/apis/rbac.authorization.k8s.io/v1/clusterroles', {
            'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRole',
            'metadata': {'name': role_name},
            'rules': [{'apiGroups': [''], 'resources': ['namespaces'],
                       'resourceNames': [namespace], 'verbs': ['get', 'delete']}]})
        cluster_binding = create(admin, '/apis/rbac.authorization.k8s.io/v1/clusterrolebindings', {
            'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'ClusterRoleBinding',
            'metadata': {'name': role_name},
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'ClusterRole', 'name': role_name},
            'subjects': [{'kind': 'ServiceAccount', 'name': 'cleanup', 'namespace': namespace}]})
        create(admin, f'/apis/rbac.authorization.k8s.io/v1/namespaces/{namespace}/roles', {
            'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'Role', 'metadata': {'name': 'cleanup'},
            'rules': [{'apiGroups': ['batch'], 'resources': ['jobs'], 'resourceNames': ['agent'],
                       'verbs': ['get', 'delete']},
                      {'apiGroups': [''], 'resources': ['serviceaccounts'], 'resourceNames': ['sandbox'],
                       'verbs': ['get', 'delete']}]})
        binding = create(admin, f'/apis/rbac.authorization.k8s.io/v1/namespaces/{namespace}/rolebindings', {
            'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'RoleBinding',
            'metadata': {'name': 'cleanup'},
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': 'cleanup'},
            'subjects': [{'kind': 'ServiceAccount', 'name': 'cleanup', 'namespace': namespace}]})
        credentials = create(admin, f'/api/v1/namespaces/{namespace}/serviceaccounts/cleanup/token', {
            'apiVersion': 'authentication.k8s.io/v1', 'kind': 'TokenRequest',
            'spec': {'expirationSeconds': 600}})
        token = credentials['status']['token']
        client = KubernetesCleanupApi(server=cluster.server, ca_file=cluster.ca_file,
                                     installation_id='install-a', token_provider=lambda: token)
        journal.register_installation('org-a', 'install-a')
        if type(variant) is int:
            with journal.transaction('org-a') as cursor:
                now = journal.now(cursor)
            configured = configured.model_copy(update={'requested_at': now, 'deadline_at': now + variant})
        row = journal.create(configured, 'install-a', 'execution-' + configured.attempt.attempt_id)
        # Seed real cluster-returned identities without asserting Ready or Running.
        with journal.transaction('org-a') as cursor:
            cursor.execute('UPDATE sandbox_runner_attempts SET resources_json=%s,revision=revision+1 '
                'WHERE organization_id=%s AND attempt_id=%s',
                (json.dumps([item.model_dump() for item in receipts]), 'org-a', row['attempt_id']))
        yield SimpleNamespace(api=client, admin=admin, journal=journal, cleanup=PostgresRunnerCleanup(journal),
            plan=configured, namespace=namespace, receipts=receipts, job=receipts[-1], binding=binding,
            job_manifest=manifests[-1], ca_file=cluster.ca_file, server=cluster.server, role_name=role_name)
    finally:
        if client:
            client.close()
        if cluster_binding:
            delete(admin, '/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/' + role_name,
                   cluster_binding['metadata']['uid'])
        # A role may have been created before its binding failed.
        observed = admin.get('/apis/rbac.authorization.k8s.io/v1/clusterroles/' + role_name)
        if observed.status_code == 200:
            delete(admin, '/apis/rbac.authorization.k8s.io/v1/clusterroles/' + role_name,
                   observed.json()['metadata']['uid'])
        if created_namespace:
            delete(admin, '/api/v1/namespaces/' + namespace, created_namespace['metadata']['uid'])
        if runtime:
            delete(admin, f'{runtime_classes}/{configured.profile.runtime_class}', runtime['metadata']['uid'])
