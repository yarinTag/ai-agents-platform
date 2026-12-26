"""Real TLS Kubernetes API and PostgreSQL cleanup dispatch integration."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from cryptography.hazmat.primitives import serialization

from runner.kubernetes_api import KubernetesApiError, KubernetesCleanupApi
from runner.deadline_controller import RunnerDeadlineController
from runner.kubernetes_cleanup import dispatch_cleanup, dispatch_expired_job, resource_path, _identity
from runner.models import OwnedResource
from storage.runner_postgres import RunnerConflict
from poc.tests.kubernetes_https_support import authority_certificate
from poc.tests.test_runner_postgres import journal
from poc.tests.runner_kubernetes_support import cluster, kube_case, create, delete, wait_job_delete_denied


def allow(plan, operation, resource):
    assert plan.attempt.organization_id == 'org-a'
    assert operation in {'Stop', 'Delete'}
    assert resource.kind == 'Job'
    return True


def test_namespaced_identity_uses_its_own_manifest_and_namespace():
    resource = OwnedResource(kind='ServiceAccount', name='worker', uid='uid-worker')
    manifest = {'metadata': {'name': 'worker', 'namespace': 'owned', 'labels': {'role': 'account'}}}
    document = {'kind': 'ServiceAccount', 'metadata': {
        'name': 'worker', 'uid': 'uid-worker', 'namespace': 'owned', 'labels': {'role': 'account'}}}
    _identity(document, resource, manifest)
    document['metadata']['namespace'] = 'other'
    with pytest.raises(KubernetesApiError):
        _identity(document, resource, manifest)


@pytest.mark.parametrize('bad', ['resource', 'operation', 'revision', 'stale'])
def test_invalid_cleanup_is_rejected_before_authorizer(kube_case, bad):
    case = kube_case
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    def forbidden(*_):
        pytest.fail('Invalid input must not invoke authorization')
    with pytest.raises(RunnerConflict):
        dispatch_cleanup(case.cleanup, case.api, 'org-a', row['attempt_id'],
            True if bad == 'revision' else row['revision'] - (bad == 'stale'),
            'Invalid' if bad == 'operation' else 'Stop',
            {} if bad == 'resource' else case.job, authorize=forbidden)


def test_prestart_namespace_cleanup_uses_namespace_manifest(kube_case):
    case = kube_case
    with case.journal.transaction('org-a') as cursor:
        cursor.execute("UPDATE sandbox_runner_attempts SET resources_json=%s,operation='Provision',"
            "state='Preparing' WHERE organization_id='org-a' AND attempt_id=%s",
            (json.dumps([r.model_dump() for r in case.receipts[:-1]]), case.plan.attempt.attempt_id))
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    result = dispatch_cleanup(case.cleanup, case.api, 'org-a', row['attempt_id'], row['revision'],
                             'Delete', case.receipts[0], authorize=lambda *_: True)
    assert result.state == 'REQUEST_ACCEPTED'
    assert case.journal.get('org-a', row['attempt_id'])['state'] == 'Stopping'


def test_inflight_start_without_job_receipt_blocks_guard_deletion(kube_case):
    case = kube_case
    with case.journal.transaction('org-a') as cursor:
        cursor.execute("UPDATE sandbox_runner_attempts SET resources_json=%s,operation='Start',"
            "operation_state='STARTED',state='Ready' WHERE organization_id='org-a' AND attempt_id=%s",
            (json.dumps([r.model_dump() for r in case.receipts[:-1]]), case.plan.attempt.attempt_id))
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    with pytest.raises(RunnerConflict, match='termination'):
        dispatch_cleanup(case.cleanup, case.api, 'org-a', row['attempt_id'], row['revision'],
            'Delete', case.receipts[0], authorize=lambda *_: pytest.fail('Guard must remain fenced'))


def test_receipt_sql_failure_reports_cleanup_journal_unconfirmed(kube_case):
    case = kube_case
    with case.journal.transaction('org-a') as cursor:
        cursor.execute("CREATE FUNCTION reject_cleanup_receipt() RETURNS trigger LANGUAGE plpgsql AS $$ "
                       "BEGIN RAISE EXCEPTION 'isolated receipt failure'; END; $$")
        cursor.execute('CREATE TRIGGER reject_cleanup_receipt BEFORE UPDATE ON sandbox_runner_cleanup '
                       'FOR EACH ROW EXECUTE FUNCTION reject_cleanup_receipt()')
    result = dispatch(case)
    assert result.state == 'UNKNOWN' and result.reason == 'CLEANUP_JOURNAL_UNCONFIRMED'
    with case.journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state FROM sandbox_runner_cleanup')
        assert cursor.fetchone()['state'] == 'STARTED'


def test_absent_namespace_is_not_termination_proof(kube_case):
    case = kube_case
    # A surviving observer identity can distinguish real 404 from a deleted SA's 401.
    binding_path = '/apis/rbac.authorization.k8s.io/v1/clusterrolebindings/' + case.role_name
    binding = case.admin.get(binding_path).json()
    binding['subjects'].append({'kind': 'ServiceAccount', 'name': 'default', 'namespace': 'default'})
    response = case.admin.put(binding_path, json=binding)
    response.raise_for_status()
    token = create(case.admin, '/api/v1/namespaces/default/serviceaccounts/default/token', {
        'apiVersion': 'authentication.k8s.io/v1', 'kind': 'TokenRequest',
        'spec': {'expirationSeconds': 600}})['status']['token']
    observer = KubernetesCleanupApi(server=case.server, ca_file=case.ca_file,
        installation_id='install-a', token_provider=lambda: token)
    try:
        delete(case.admin, resource_path(case.namespace, case.receipts[0]), case.receipts[0].uid)
        row = case.journal.get('org-a', case.plan.attempt.attempt_id)
        result = dispatch_cleanup(case.cleanup, observer, 'org-a', row['attempt_id'], row['revision'],
                                  'Stop', case.job, authorize=allow)
        assert result.reason == 'NAMESPACE_ABSENT_NOT_TERMINATION_PROOF'
        assert result.state == 'NOT_DISPATCHED'
        assert case.journal.get('org-a', row['attempt_id'])['state'] == 'Stopping'
    finally:
        observer.close()


def dispatch(case, operation='Stop', authorize=allow):
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    return dispatch_cleanup(case.cleanup, case.api, 'org-a', row['attempt_id'], row['revision'],
                            operation, case.job, authorize=authorize)


@pytest.mark.parametrize('operation', ['Stop', 'Delete'])
def test_real_uid_delete_is_acknowledged_without_claiming_release(kube_case, operation):
    case = kube_case
    result = dispatch(case, operation)
    assert result.state == 'REQUEST_ACCEPTED'
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    assert row['revoked'] and row['state'] == 'Stopping'
    with case.journal.transaction('org-a') as cursor:
        cursor.execute('SELECT * FROM sandbox_runner_cleanup')
        receipt = cursor.fetchone()
        assert receipt['acknowledged_uid'] == case.job.uid
        assert receipt['state'] == 'REQUEST_ACCEPTED'
    with pytest.raises(RunnerConflict, match='again'):
        dispatch(case, operation)


@pytest.mark.parametrize('kube_case', [8], indirect=True)
def test_deadline_stop_uses_db_time_and_retires_the_exact_job_uid(kube_case):
    case = kube_case
    attempt = case.plan.attempt.attempt_id
    path = resource_path(case.namespace, case.job)
    initial = case.journal.get('org-a', attempt)
    with pytest.raises(RunnerConflict, match='expired immutable attempt deadline'):
        dispatch_expired_job(case.cleanup, case.api, 'org-a', attempt, authorize=lambda *_: True)
    assert case.journal.get('org-a', attempt)['revision'] == initial['revision']
    assert case.admin.get(path).json()['metadata']['uid'] == case.job.uid

    wait_until = time.monotonic() + 12
    while time.monotonic() < wait_until:
        with case.journal.transaction('org-a') as cursor:
            if case.journal.now(cursor) >= case.plan.deadline_at:
                break
        time.sleep(0.15)
    else:
        pytest.fail('Disposable attempt did not expire in PostgreSQL.')
    with pytest.raises(RunnerConflict, match='policy denied'):
        dispatch_expired_job(case.cleanup, case.api, 'org-a', attempt, authorize=lambda *_: None)
    assert case.journal.get('org-a', attempt)['revision'] == initial['revision']

    result = dispatch_expired_job(case.cleanup, case.api, 'org-a', attempt, authorize=lambda *_: True)
    assert result.state == 'REQUEST_ACCEPTED'
    assert result.reason == 'DELETE_ACCEPTED_NOT_TERMINATION_PROOF'
    row = case.journal.get('org-a', attempt)
    assert row['revoked'] and row['state'] == 'Stopping'
    with case.journal.transaction('org-a') as cursor:
        cursor.execute('SELECT acknowledged_uid FROM sandbox_runner_cleanup')
        assert cursor.fetchone()['acknowledged_uid'] == case.job.uid
        cursor.execute("SELECT count(*) AS count FROM sandbox_runner_history WHERE event='DEADLINE_STOP_STARTED'")
        assert cursor.fetchone()['count'] == 1
    with pytest.raises(RunnerConflict, match='again'):
        dispatch_expired_job(case.cleanup, case.api, 'org-a', attempt, authorize=lambda *_: True)


@pytest.mark.parametrize('kube_case', [4], indirect=True)
def test_deadline_controllers_stop_the_same_expired_job_only_once(kube_case):
    case = kube_case
    attempt = case.plan.attempt.attempt_id
    stop = Event()
    controller = RunnerDeadlineController(case.cleanup, case.api, 'org-a', authorize=lambda *_: True,
                                          batch_size=1)
    with ThreadPoolExecutor(max_workers=2) as workers:
        running = [workers.submit(controller.run, stop) for _ in range(2)]
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                with case.journal.transaction('org-a') as cursor:
                    cursor.execute("SELECT acknowledged_uid FROM sandbox_runner_cleanup WHERE state='REQUEST_ACCEPTED'")
                    receipts = cursor.fetchall()
                if receipts:
                    break
                time.sleep(0.15)
            else:
                pytest.fail('The deadline controllers did not acknowledge the Job deletion.')
        finally:
            stop.set()
        for worker in running:
            worker.result(timeout=12)
    assert [receipt['acknowledged_uid'] for receipt in receipts] == [case.job.uid]
    row = case.journal.get('org-a', attempt)
    assert row['revoked'] and row['state'] == 'Stopping'
    with case.journal.transaction('org-a') as cursor:
        cursor.execute("SELECT count(*) AS count FROM sandbox_runner_history WHERE event='DEADLINE_STOP_STARTED'")
        assert cursor.fetchone()['count'] == 1
    assert case.cleanup.expired_jobs('org-a', case.api.installation_id) == []


@pytest.mark.parametrize('kube_case', ['running-deadline'], indirect=True)
def test_deadline_stop_removes_a_running_pod_without_settling_release(kube_case):
    case = kube_case
    attempt = case.plan.attempt.attempt_id
    pod_list = f'/api/v1/namespaces/{case.namespace}/pods'
    job_path = resource_path(case.namespace, case.job)
    pod = _wait_for_document(case.admin, pod_list, lambda items: next((
        item for item in items['items']
        if item.get('status', {}).get('phase') == 'Running'
        and item['metadata']['ownerReferences'][0]['uid'] == case.job.uid
        and item['status']['containerStatuses'][0]['state'].get('running')
    ), None), timeout=40)
    pod_path = f"{pod_list}/{pod['metadata']['name']}"
    pod_uid = pod['metadata']['uid']
    container_id = pod['status']['containerStatuses'][0]['containerID']
    with case.journal.transaction('org-a') as cursor:
        assert case.journal.now(cursor) < case.plan.deadline_at
    _set_pod_observation_finalizer(case.admin, pod_path, pod_uid, enabled=True)

    stop = Event()
    controller = RunnerDeadlineController(case.cleanup, case.api, 'org-a', authorize=lambda *_: True)
    with ThreadPoolExecutor(max_workers=1) as worker:
        loop = worker.submit(controller.run, stop)
        try:
            terminated = _wait_for_document(case.admin, pod_path, lambda item: (
                item if item['metadata'].get('deletionTimestamp')
                and item['status']['containerStatuses'][0]['state'].get('terminated') else None
            ), timeout=85)
            assert terminated['metadata']['uid'] == pod_uid
            status = terminated['status']['containerStatuses'][0]
            assert status['containerID'] == container_id and status['restartCount'] == 0
            assert status['state']['terminated']['finishedAt']
        finally:
            stop.set()
            _set_pod_observation_finalizer(case.admin, pod_path, pod_uid, enabled=False)
        loop.result(timeout=12)
    for path in (pod_path, job_path):
        _wait_for_document(case.admin, path, lambda item: None, timeout=25, absent=True)
    current = case.journal.get('org-a', attempt)
    assert current['revoked'] and current['state'] == 'Stopping'
    with case.journal.transaction('org-a') as cursor:
        cursor.execute('SELECT state, acknowledged_uid FROM sandbox_runner_cleanup')
        receipt = cursor.fetchone()
        assert (receipt['state'], receipt['acknowledged_uid']) == ('REQUEST_ACCEPTED', case.job.uid)


def _wait_for_document(admin, path, select, *, timeout, absent=False):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = admin.get(path)
        if absent and response.status_code == 404:
            return
        response.raise_for_status()
        selected = select(response.json())
        if selected:
            return selected
        time.sleep(0.2)
    pytest.fail(f'Disposable Kubernetes observation timed out at {path}.')


def _set_pod_observation_finalizer(admin, path, uid, *, enabled):
    key = 'test.platform.ai/observe-termination'
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = admin.get(path)
        if not enabled and response.status_code == 404:
            return
        response.raise_for_status()
        metadata = response.json()['metadata']
        assert metadata['uid'] == uid
        finalizers = [value for value in metadata.get('finalizers', []) if value != key]
        if enabled:
            finalizers.append(key)
        response = admin.patch(path, json={'metadata': {
            'finalizers': finalizers, 'resourceVersion': metadata['resourceVersion'],
        }}, headers={'Content-Type': 'application/merge-patch+json'})
        if response.status_code == 409:
            continue
        response.raise_for_status()
        return
    pytest.fail('Could not update the disposable Pod observation finalizer.')


def test_replaced_job_is_preserved_by_read_identity_guard(kube_case):
    case = kube_case
    path = resource_path(case.namespace, case.job)
    delete(case.admin, path, case.job.uid)
    replacement = create(case.admin, path.rsplit('/', 1)[0], case.job_manifest)
    assert replacement['metadata']['uid'] != case.job.uid
    assert dispatch(case).state == 'NOT_DISPATCHED'
    assert case.admin.get(path).json()['metadata']['uid'] == replacement['metadata']['uid']


def test_uid_precondition_blocks_replacement_after_read(kube_case):
    case = kube_case
    calls = []
    path = resource_path(case.namespace, case.job)

    def replace_before_delete(plan, operation, resource):
        allow(plan, operation, resource)
        calls.append(True)
        if len(calls) == 2:
            delete(case.admin, path, case.job.uid)
            create(case.admin, path.rsplit('/', 1)[0], case.job_manifest)
        return True

    assert dispatch(case, authorize=replace_before_delete).state == 'UNKNOWN'
    assert case.admin.get(path).json()['metadata']['uid'] != case.job.uid
    with pytest.raises(RunnerConflict, match='Unresolved'):
        dispatch(case)


def test_absence_is_not_termination_evidence(kube_case):
    case = kube_case
    delete(case.admin, resource_path(case.namespace, case.job), case.job.uid)
    result = dispatch(case)
    assert result.state == 'NOT_DISPATCHED'
    assert result.reason == 'RESOURCE_ABSENT_NOT_TERMINATION_PROOF'
    assert case.journal.get('org-a', case.plan.attempt.attempt_id)['state'] == 'Stopping'


def test_policy_revocation_before_mutation_preserves_job(kube_case):
    case = kube_case
    calls = []

    def current_policy(plan, operation, resource):
        allow(plan, operation, resource)
        calls.append(True)
        if len(calls) == 2:
            raise PermissionError('private policy detail must not escape')
        return True

    result = dispatch(case, authorize=current_policy)
    assert result.state == 'NOT_DISPATCHED'
    assert 'private' not in str(result)
    assert case.admin.get(resource_path(case.namespace, case.job)).status_code == 200


def test_recovery_epoch_change_before_dispatch_preserves_job(kube_case):
    case = kube_case
    calls = []

    def recover(plan, operation, resource):
        allow(plan, operation, resource)
        calls.append(True)
        if len(calls) == 2:
            case.journal.rotate_recovery_epoch('org-a', 'install-a')
        return True

    assert dispatch(case, authorize=recover).state == 'NOT_DISPATCHED'
    assert case.admin.get(resource_path(case.namespace, case.job)).status_code == 200


def test_guard_resources_remain_until_independent_termination_proof(kube_case):
    case = kube_case
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    for resource in case.receipts[:-1]:
        with pytest.raises(RunnerConflict, match='termination'):
            dispatch_cleanup(case.cleanup, case.api, 'org-a', row['attempt_id'], row['revision'],
                             'Delete', resource, authorize=allow)
    assert not case.journal.get('org-a', row['attempt_id'])['revoked']


def test_real_rbac_denial_after_preflight_remains_uncertain(kube_case):
    case = kube_case
    calls = []

    def revoke_rbac(plan, operation, resource):
        allow(plan, operation, resource)
        calls.append(True)
        if len(calls) == 2:
            path = f'/apis/rbac.authorization.k8s.io/v1/namespaces/{case.namespace}/rolebindings/cleanup'
            delete(case.admin, path, case.binding['metadata']['uid'])
            wait_job_delete_denied(case.admin, case.namespace)
        return True

    assert dispatch(case, authorize=revoke_rbac).state == 'UNKNOWN'
    assert case.admin.get(resource_path(case.namespace, case.job)).status_code == 200


def test_cluster_binding_cannot_select_another_installation(kube_case):
    case = kube_case
    case.api.installation_id = 'another-installation'
    with pytest.raises(RunnerConflict, match='cluster'):
        dispatch(case)
    assert not case.journal.get('org-a', case.plan.attempt.attempt_id)['revoked']


def test_prestart_guard_cleanup_uses_real_api_uid(kube_case):
    case = kube_case
    delete(case.admin, resource_path(case.namespace, case.job), case.job.uid)
    with case.journal.transaction('org-a') as cursor:
        cursor.execute('UPDATE sandbox_runner_attempts SET resources_json=%s,revision=revision+1',
                       (json.dumps([item.model_dump() for item in case.receipts[:-1]]),))
    row = case.journal.get('org-a', case.plan.attempt.attempt_id)
    account = next(item for item in case.receipts if item.kind == 'ServiceAccount')

    def authorize(plan, operation, resource):
        assert plan == case.plan and operation == 'Delete' and resource == account
        return True

    result = dispatch_cleanup(case.cleanup, case.api, 'org-a', row['attempt_id'], row['revision'],
                              'Delete', account, authorize=authorize)
    assert result.state == 'REQUEST_ACCEPTED'


def test_transport_rejects_plain_http_and_unapproved_endpoints(kube_case):
    case = kube_case
    with pytest.raises(KubernetesApiError, match='CONFIGURATION'):
        KubernetesCleanupApi(server='http://127.0.0.1', ca_file=case.ca_file,
                             installation_id='install-a', token_provider=lambda: 'unused')
    with pytest.raises(KubernetesApiError, match='ENDPOINT'):
        case.api.get('/api/v1/secrets')


def test_actual_tls_rejection_has_secret_free_diagnostics(kube_case, tmp_path):
    case = kube_case
    _, unrelated_ca = authority_certificate()
    ca_file = tmp_path / 'unrelated-ca.pem'
    ca_file.write_bytes(unrelated_ca.public_bytes(serialization.Encoding.PEM))
    client = KubernetesCleanupApi(server=case.server, ca_file=ca_file,
                                 installation_id='install-a', token_provider=lambda: 'private-test-token')
    try:
        with pytest.raises(KubernetesApiError, match='CLUSTER_REQUEST_FAILED') as error:
            client.get(resource_path(case.namespace, case.receipts[0]))
        assert 'private' not in str(error.value)
    finally:
        client.close()


def test_cleanup_rejects_implicit_or_nonboolean_authority(kube_case):
    case = kube_case
    attempt = case.plan.attempt.attempt_id
    before = case.journal.get('org-a', attempt)
    for decision in (None, False, 1, 'allowed'):
        with pytest.raises(RunnerConflict, match='policy denied'):
            dispatch(case, authorize=lambda *_: decision)
        assert case.journal.get('org-a', attempt) == before
        assert case.admin.get(resource_path(case.namespace, case.job)).status_code == 200
