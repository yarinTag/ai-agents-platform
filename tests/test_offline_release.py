"""Local release fixtures only. No cluster, registry, application DB or provider."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

import pytest
import yaml
from cryptography.hazmat.primitives import serialization as pem
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from deploy.airgap.build_airgap_bundle import build_airgap_bundle
from deploy.airgap.release import COMPONENTS, fingerprint, preflight, read_json, verify_release, main
from deploy.airgap.gate import JOURNEYS, LIMITS, evaluate, values_hash
from deploy.airgap.model_quality import SCENARIOS
from deploy.airgap.network_evidence import expected_flows

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'
CHART = DEPLOY / 'helm' / 'ai-agents-platform'


def test_init_container_validates_storage_and_tls_offline(tmp_path, monkeypatch):
    pytest.importorskip('psycopg2')
    from deploy.preflight import check_mounts
    from tests.kubernetes_https_support import authority_certificate
    from psycopg2.extensions import make_dsn

    ca, dsn, config = (tmp_path / name for name in ('ca.pem', 'postgres.dsn', 'backend.json'))
    _, certificate = authority_certificate()
    ca.write_bytes(certificate.public_bytes(pem.Encoding.PEM))
    write(config, dict(backend='postgres', organization_id='org-pilot', recovery_epoch=1,
                       authority_decision_id='a' * 32, namespace='tenant_live', target_dsn_file=str(dsn)))
    monkeypatch.setenv('PLATFORM_STORAGE_BACKEND_CONFIG', str(config))
    monkeypatch.setenv('PLATFORM_DATABASE_HOST', 'db.example.test')
    dsn.write_text(make_dsn(host='db.example.test', sslmode='verify-full', sslrootcert=str(ca)))
    assert check_mounts(tmp_path, ca, dsn)[0].backend == 'postgres'
    from deploy.private_transport import broker_tls
    monkeypatch.setenv('PLATFORM_CUSTOM_CA_BUNDLE', str(ca))
    monkeypatch.setenv('PLATFORM_RABBITMQ_HOST', 'queue.example.test')
    broker = 'amqps://pilot:fixture@queue.example.test:5671/'
    assert broker_tls(broker).check_hostname
    for invalid in (broker + '?no_verify_ssl=1', broker.replace('amqps', 'amqp'),
                    broker.replace('5671', '6000'), broker.replace('queue.', 'other.')):
        with pytest.raises(ValueError):
            broker_tls(invalid)
    with pytest.raises(OSError):
        check_mounts(tmp_path / 'absent', ca, dsn)
    dsn.write_text(make_dsn(host='db.example.test', sslmode='verify-full', sslrootcert=str(ca), hostaddr='10.0.0.2'))
    with pytest.raises(ValueError, match='pinned'):
        check_mounts(tmp_path, ca, dsn)
    dsn.write_text(make_dsn(host='db.example.test', sslmode='require'))
    with pytest.raises(ValueError, match='verify-full'):
        check_mounts(tmp_path, ca, dsn)
    ca.write_bytes(b'PRIVATE KEY')
    with pytest.raises(ValueError, match='CA bundle'):
        check_mounts(tmp_path, ca, dsn)


def keypair():
    key = Ed25519PrivateKey.generate()
    return (key.private_bytes(pem.Encoding.PEM, pem.PrivateFormat.PKCS8, pem.NoEncryption()),
            key.public_key().public_bytes(pem.Encoding.PEM, pem.PublicFormat.SubjectPublicKeyInfo))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


def image(layout, name, *, config=None):
    def blob(data, media):
        sha = hashlib.sha256(data).hexdigest()
        dest = layout / 'blobs' / 'sha256' / sha
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return {'mediaType': 'application/vnd.oci.image.' + media, 'digest': 'sha256:' + sha, 'size': len(data)}
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        tar.addfile(tarfile.TarInfo(name))
    layer = blob(stream.getvalue(), 'layer.v1.tar')
    cfg = blob(json.dumps({'architecture': 'amd64', 'os': 'linux', 'config': config or {},
                           'rootfs': {'type': 'layers', 'diff_ids': [layer['digest']]}}).encode(), 'config.v1+json')
    manifest = blob(json.dumps({'schemaVersion': 2, 'config': cfg, 'layers': [layer]}).encode(), 'manifest.v1+json')
    write(layout / 'oci-layout', {'imageLayoutVersion': '1.0.0'})
    write(layout / 'index.json', {'schemaVersion': 2, 'manifests': [manifest]})
    return manifest['digest']


@pytest.fixture
def pilot(tmp_path):
    publisher, public = keypair()
    reviewer, review = keypair()
    policy = read_json(DEPLOY / 'airgap/examples/policy.json')
    inventory = read_json(DEPLOY / 'airgap/examples/inventory.json')
    policy['values']['oidc']['profileSha256'] = inventory['oidc']['profileSha256'] = 'e' * 64
    inventory.update({k: True for k, v in inventory.items() if v is False})
    policy.update(publishers=[fingerprint(public)], reviewers=[fingerprint(review)], challenge=os.urandom(32).hex())
    write(tmp_path / 'release/lock.json', policy['lock'])
    digests = {}
    for name in COMPONENTS:
        digests[name] = image(tmp_path / 'images' / name, name)
        write(tmp_path / 'sbom' / (name + '.json'), {'bomFormat': 'CycloneDX', 'metadata': {'component': {
            'name': name, 'hashes': [{'alg': 'SHA-256', 'content': digests[name][7:]}]}}})
    root = tmp_path / 'bundle'
    sources = [('helm', CHART)] + [(category, tmp_path / category) for category in ('release', 'images', 'sbom')]
    def build(dest, items=sources):
        policy['manifest_sha256'] = build_airgap_bundle(dest, sources=items, private_key_pem=publisher,
                                                        image_digests=digests)['manifest_sha256']
    build(root)
    release = verify_release(root, public, policy)
    values = preflight(release, policy, inventory)
    return root, public, policy, inventory, release, values, reviewer, review, build


@pytest.mark.parametrize('failure', ['revoked', 'wrong_lock', 'missing_sbom', 'wrong_layer', 'wrong_arch'])
def test_invalid_release_rejected_before_registry_write(pilot, failure, tmp_path):
    root, public, policy, _, _, _, _, _, build = pilot
    if failure == 'revoked':
        policy['revoked'] = policy['publishers']
    elif failure == 'wrong_lock':
        policy['lock']['postgres'] = '17.0'
    else:
        if failure == 'missing_sbom':
            (tmp_path / 'sbom/api.json').unlink()
        elif failure == 'wrong_layer':
            next((tmp_path / 'images/api/blobs/sha256').iterdir()).write_bytes(b'changed')
        else:
            policy['lock']['architecture'] = 'arm64'
            write(tmp_path / 'release/lock.json', policy['lock'])
        root = tmp_path / 'resigned'
        build(root)
    with pytest.raises((ValueError, OSError)):
        verify_release(root, public, policy)


@pytest.mark.parametrize('field', ['rbac', 'ca_valid', 'storage_rwx', 'postgres_authority', 'cni_enforced'])
def test_failed_installation_probe_blocks_output(pilot, field):
    _, _, policy, inventory, release, *_ = pilot
    inventory[field] = False
    with pytest.raises(ValueError):
        preflight(release, policy, inventory)


def test_helm_preflight_and_render(pilot, tmp_path, capsys):
    root, public, policy, inventory, release, values, *_ = pilot
    write(tmp_path / 'site.json', policy)
    write(tmp_path / 'inventory.json', inventory)
    (tmp_path / 'publisher.pem').write_bytes(public)
    assert main(['preflight', '--bundle', root.as_posix(), '--public-key', str(tmp_path / 'publisher.pem'),
                 '--policy', str(tmp_path / 'site.json'), '--inventory', str(tmp_path / 'inventory.json')]) == 0
    assert json.loads(capsys.readouterr().out) == values
    helm = os.getenv('HELM_BIN') or shutil.which('helm')
    if not helm:
        pytest.skip('HELM_BIN or Helm required for rendering')
    chart = str(root / 'helm')
    config = tmp_path / 'site-values.json'
    write(config, values)
    subprocess.run([helm, 'lint', chart, '--strict', '-f', str(config)], check=True)
    command = [helm, 'template', 'pilot', chart, '-f', str(config)]
    rendered = list(yaml.safe_load_all(subprocess.check_output(command)))
    assert {r['metadata']['name'] for r in rendered if r['kind'] == 'Service'} == {'pilot-api', 'pilot-dashboard'}
    deployments = [r['spec']['template']['spec'] for r in rendered if r['kind'] == 'Deployment']
    policies = [r['spec'] for r in rendered if r['kind'] == 'NetworkPolicy']
    assert len([p for p in policies if p.get('egress')]) == 2
    assert {port['port'] for p in policies for rule in p.get('egress', []) for port in rule['ports']} == {443, 5432, 5671}
    for p in policies:
        for ingress in p.get('ingress', []):
            source, = ingress['from']
            assert source['podSelector']['matchLabels']['app.kubernetes.io/component'] == 'controller'
    assert len(deployments) == 3
    idp, = [r['spec'] for r in rendered if r['metadata']['name'] == 'pilot-idp-egress']
    assert idp['podSelector']['matchLabels']['app.kubernetes.io/component'] == 'api'
    assert idp['egress'] == [{'to': [{'ipBlock': {'cidr': '10.20.1.10/32'}}],
                             'ports': [{'protocol': 'TCP', 'port': 443}]}]
    for pod in deployments:
        container, = pod['containers']
        name = container['name']
        assert any(v['name'] == 'oidc-profile' for v in pod['volumes']) == (name == 'api')
        assert container['image'].endswith('@' + release['images'][name]['image']['digest'])
        assert not pod['automountServiceAccountToken'] and all('hostPath' not in v for v in pod['volumes'])
        if name != 'dashboard':
            assert pod['hostAliases'] == [{'ip': '10.20.1.8', 'hostnames': ['db.example.test']},
                                          {'ip': '10.20.1.9', 'hostnames': ['queue.example.test']}]
            assert {'name': 'PLATFORM_CONNECTIVITY', 'value': 'air_gapped'} in container['env']
            assert pod['initContainers'][0]['command'] == ['python', '-m', 'deploy.preflight']
            volumes = {v['name']: v for v in pod['volumes']}
            assert volumes['platform-data']['persistentVolumeClaim']['claimName'] == values['tenantStorageClaim']
            assert volumes['postgres-dsn']['secret']['secretName'] == values['postgresDsnSecret']
    for invalid in ('networkPolicy.databaseCidrs[0]=10.0.0.0/8', 'networkPolicy.rabbitmqCidrs[0]=8.8.8.8/32',
                    'oidc.address=8.8.8.8', 'oidc.port=0', 'oidc.profileSecret=', 'oidc.profileSha256=bad',
                    'api.image.digest=latest', 'networkPolicy.enabled=false', 'tenantStorageClaim=',
                    'networkPolicy.databaseCidrs[0]=0.0.0.0/0'):
        assert subprocess.run(command + ['--set', invalid], capture_output=True).returncode != 0


@pytest.mark.parametrize('failure', [None, 'quality', 'p95', 'revoked', 'stale', 'network', 'restore', 'missing', 'bool',
                                     'tool', 'no-call', 'malformed', 'profile', 'duplicate', 'patch', 'usage',
                                     'ipv6', 'no-trace', 'node-leak', 'broker-denied'])
def test_signed_evidence_gate(pilot, tmp_path, failure):
    _, _, policy, _, release, values, reviewer, review, _ = pilot
    report = dict.fromkeys(LIMITS, 0)
    policy['inference']['fixture_sha256'] = 'f' * 64
    report.update(schema='pilot.v2', challenge=policy['challenge'], lock=policy['lock'],
                  inference=dict(policy['inference']),
                  manifest_sha256=release['manifest_sha256'], values_sha256=values_hash(values),
                  journeys=dict.fromkeys(JOURNEYS, True), operator_minutes=90, observation_days=30,
                  availability_pct=99.5, concurrent_domains=4, max_writers_per_domain=1,
                  tasks={name: dict(accepted=i < 18, duration_s=600, interventions=0, inference_s=100,
                                    scenario=SCENARIOS[i // 5], observation_sha256=hashlib.sha256(name.encode()).hexdigest(),
                                    reviewer_id='reviewer', input_tokens=500, output_tokens=20, peak_context=520,
                                    peak_memory_mib=1024, tool_calls=1, failed_tools=0, retries=0, invalid_outputs=0,
                                    artifact_sha256='b' * 64, regression_passed=True)
                         for i, name in enumerate(policy['benchmark_ids'])},
                  soak=[dict(attempt_id=str(i), ready_s=120, cleanup_s=120, cached=True, input_mib=100,
                             released=True) for i in range(100)])
    for journey in JOURNEYS:
        if failure == 'missing' and journey == 'login':
            continue
        receipt = dict(journey=journey, challenge=policy['challenge'], passed=True, observation_id='receipt-' + journey)
        if journey == 'network_capture':
            flows = {key: dict(outcome=value, samples=1, trace_sha256=hashlib.sha256(key.encode()).hexdigest())
                     for key, value in expected_flows(values).items()}
            if failure == 'ipv6':
                flows['attempt/internet-v6']['outcome'] = 'allowed'
            if failure == 'no-trace':
                del flows['api/dns-udp']
            if failure == 'node-leak':
                flows['node/failure']['outcome'] = 'external'
            if failure == 'broker-denied':
                flows['worker/10.20.1.9:5671']['outcome'] = 'denied'
            receipt.update(flows=flows, cilium=policy['lock']['cilium'])
        write(tmp_path / 'proof' / (journey + '.json'), receipt)
    if failure == 'tool':
        report['tasks']['case-11']['failed_tools'] = 1
    if failure == 'no-call':
        report['tasks']['case-11']['tool_calls'] = 0
    if failure == 'malformed':
        report['tasks']['case-2']['invalid_outputs'] = 1
    if failure == 'profile':
        report['inference']['server_version'] = 'unreviewed'
    if failure == 'duplicate':
        report['tasks']['case-3']['observation_sha256'] = report['tasks']['case-2']['observation_sha256']
    if failure == 'patch':
        report['tasks']['case-16']['regression_passed'] = False
    if failure == 'usage':
        report['tasks']['case-16']['output_tokens'] = True
    if failure == 'quality':
        report['tasks']['case-1']['accepted'] = False
    if failure == 'p95':
        for row in report['soak'][:6]:
            row['ready_s'] = 121
    if failure == 'revoked':
        policy['revoked'] = policy['reviewers']
    if failure == 'stale':
        policy['challenge'] = 'a' * 64
    if failure == 'network':
        report['external_connections'] = 1
    if failure == 'restore':
        report['rto_s'] = 14401
    if failure == 'bool':
        report['termination_s'] = False
    write(tmp_path / 'report/observations.json', report)
    evidence = tmp_path / 'evidence'
    build_airgap_bundle(evidence, private_key_pem=reviewer,
                        sources=[('report', tmp_path / 'report'), ('proof', tmp_path / 'proof')])
    if failure:
        with pytest.raises(ValueError):
            evaluate(release, policy, evidence, review, values)
    else:
        assert evaluate(release, policy, evidence, review, values)['decision'] == 'PASS'
