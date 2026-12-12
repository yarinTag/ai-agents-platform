"""Cleanup evidence, real local TLS rejection and disposable PostgreSQL settlement."""
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from poc.tests.kubernetes_https_support import tls_error_server
from poc.tests.test_runner_postgres import journal
from poc.tests.test_runner_postgres_cleanup import begin, finish, recorded
from runner.cleanup_evidence import (ReleaseObservation, TerminationObservation,
    sign_cleanup_observation, verify_cleanup_observation)
from runner.kubernetes_api import KubernetesApiError, KubernetesCleanupApi
from runner.models import OwnedResource
from runner.releasing import PostgresClusterReleaser
from storage.runner_cleanup_evidence import CleanupTrust
from storage.runner_postgres import RunnerConflict
from storage.runner_postgres_cleanup import PostgresRunnerCleanup


def base_fields(**values):
    return dict({'organization_id': 'org-a', 'installation_id': 'install-a', 'attempt_id': 'a' * 32,
                 'plan_sha256': 'b' * 64, 'cluster_connection_sha256': 'c' * 64,
                 'recovery_epoch': 1, 'observed_at': 100}, **values)


def termination(**binding):
    return TerminationObservation(**base_fields(**binding), namespace_uid='namespace-uid', job_uid='job-uid',
        job_request_sha256='d' * 64, execution_fence_sha256='e' * 64, all_workloads_terminated_sha256='f' * 64)


def release_evidence(**binding):
    return ReleaseObservation(**base_fields(**binding), attempt_revision=9, receipts_sha256='1' * 64,
        runtime_and_storage_removed_sha256='2' * 64, network_removed_sha256='3' * 64,
        broker_credentials_revoked_sha256='4' * 64)


def test_cleanup_proof_is_bound_to_scope_key_purpose_and_freshness():
    key = Ed25519PrivateKey.generate()
    observed = termination()
    proof = sign_cleanup_observation(observed, key)
    assert verify_cleanup_observation(proof, key.public_key(), TerminationObservation, now=100, fresh=True) == observed
    changed = proof.model_copy(update={'observation': observed.model_copy(update={'job_uid': 'another-job'})})
    with pytest.raises(PermissionError, match='SIGNATURE_DENIED'):
        verify_cleanup_observation(changed, key.public_key(), TerminationObservation, now=101, fresh=True)
    with pytest.raises(PermissionError, match='SIGNATURE_DENIED'):
        verify_cleanup_observation(proof, Ed25519PrivateKey.generate().public_key(), TerminationObservation,
                                   now=101, fresh=True)
    with pytest.raises(PermissionError, match='OUTSIDE_SCOPE'):
        verify_cleanup_observation(proof, key.public_key(), TerminationObservation, now=160, fresh=True)
    with pytest.raises(PermissionError, match='OUTSIDE_SCOPE'):
        verify_cleanup_observation(sign_cleanup_observation(release_evidence(), key), key.public_key(),
                                   TerminationObservation, now=101, fresh=True)


@pytest.fixture
def cleanup_api(tls_error_server, tmp_path):
    server, certificate = tls_error_server
    ca = tmp_path / 'cleanup-ca.pem'
    ca.write_text(certificate, encoding='ascii')
    api = KubernetesCleanupApi(server=server.endpoint, ca_file=ca,
        installation_id='install-a', token_provider=lambda: 'local-tls-token')
    try:
        yield api, server
    finally:
        api.close()


def test_tls_cleanup_treats_only_typed_not_found_as_absence(cleanup_api):
    api, server = cleanup_api
    path = '/api/v1/namespaces/sbx-' + 'a' * 24 + '-' + 'b' * 32
    server.response_status = 404
    with pytest.raises(KubernetesApiError):
        api.get(path)
    server.response_reason = 'NotFound'
    assert api.get(path) is None
    assert server.mutations == []


def test_termination_gates_guard_cleanup_and_release_stays_terminal(journal, cleanup_api):
    api, server = cleanup_api
    _, _, row, namespace = recorded(journal)
    key = Ed25519PrivateKey.generate()
    trust = CleanupTrust(api.connection_sha256, key.public_key())
    cleanup = PostgresRunnerCleanup(journal, trust=trust)
    job = OwnedResource(kind='Job', name='agent', uid='job-uid')
    job_digest = 'd' * 64
    org, attempt = row['organization_id'], row['attempt_id']
    with journal.transaction(org) as cursor:
        # Seed a settled create receipt for the cleanup journal contract.
        cursor.execute("UPDATE sandbox_runner_attempts SET resources_json=%s,operation='Start' WHERE attempt_id=%s",
                       (json.dumps([namespace.model_dump(), job.model_dump()]), attempt))
        cursor.execute('INSERT INTO sandbox_runner_effects '
            '(organization_id,execution_id,effect_id,attempt_id,request_sha256,owner_epoch,recovery_epoch,state,receipt_json,updated_at) '
            "VALUES (%s,%s,%s,%s,%s,%s,%s,'SUCCEEDED',%s,%s)",
            (org, row['execution_id'], 'cluster-create:' + attempt + ':Job', attempt, job_digest,
             row['owner_epoch'], row['recovery_epoch'],
             json.dumps({'kind': 'kubernetes-create', 'resource': job.model_dump()}), journal.now(cursor)))
    journal.revoke(org, attempt)
    row = journal.get(org, attempt)
    with pytest.raises(RunnerConflict):
        begin(cleanup, row, namespace)
    observed = termination(attempt_id=attempt, plan_sha256=row['plan_sha256'],
                           cluster_connection_sha256=api.connection_sha256, observed_at=row['updated_at'])
    observed = observed.model_copy(update={'namespace_uid': namespace.uid})
    row = cleanup.verify_termination(org, attempt, row['revision'], sign_cleanup_observation(observed, key),
                                     authorize=allow)
    claim = begin(cleanup, row, namespace)
    finish(cleanup, claim, 'UNKNOWN')
    row = journal.get(org, attempt)
    releaser = PostgresClusterReleaser(cleanup, api, allow)
    with pytest.raises(RunnerConflict, match='Unresolved cleanup'):
        releaser.receipts_sha256(org, attempt, row['revision'])
    finish(cleanup, claim, 'REQUEST_ACCEPTED', namespace.uid)
    row = journal.get(org, attempt)
    observed_release = ReleaseObservation(organization_id=org, installation_id=row['installation_id'],
        attempt_id=attempt, plan_sha256=row['plan_sha256'], cluster_connection_sha256=api.connection_sha256,
        recovery_epoch=row['recovery_epoch'], observed_at=row['updated_at'], attempt_revision=row['revision'],
        receipts_sha256=releaser.receipts_sha256(org, attempt, row['revision']),
        runtime_and_storage_removed_sha256='2' * 64, network_removed_sha256='3' * 64,
        broker_credentials_revoked_sha256='4' * 64)
    proof = sign_cleanup_observation(observed_release, key)
    with pytest.raises(KubernetesApiError):
        releaser.release(org, attempt, row['revision'], proof)
    assert journal.get(org, attempt) == row
    server.response_status, server.response_reason = 404, 'NotFound'
    released = releaser.release(org, attempt, row['revision'], proof)
    assert released['state'] == 'Released' and released['revoked'] and not released['claim_token']
    assert server.mutations == []
    journal.rotate_recovery_epoch(org, row['installation_id'])
    assert journal.get(org, attempt) == released


def allow(_cursor, _plan):
    return True
