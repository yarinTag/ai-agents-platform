"""Offline AI-73 checks. The synthetic OCI fixture is never launched."""
import time
import pytest
from deploy.airgap.build_airgap_bundle import build_airgap_bundle
from deploy.airgap.release import fingerprint
from runner.custom_engine import enroll, custom_policy
from runner.custom_events import EngineEvents
from tests.test_offline_release import image, write, keypair
from tests.test_runner_journal import make_plan


@pytest.mark.parametrize('change',['ok','different_pod','different_job','restart','nonzero','missing_exit'])
def test_exact_terminal_custom_container(change):
    from types import SimpleNamespace
    from runner.custom_controller import exit_code
    from storage.runner_postgres import RunnerConflict
    claim = SimpleNamespace(pod_name='pod',pod_uid='original',node_name='node',job_uid='job')
    owner = dict(kind='Job',apiVersion='batch/v1',uid='job',controller=True)
    term = dict(containerID='containerd://a',exitCode=0,reason='Completed',finishedAt='2026-12-31T00:00:00Z')
    status = dict(name='agent',containerID='containerd://a',restartCount=0,state=dict(terminated=term))
    pod = dict(apiVersion='v1',kind='Pod',metadata=dict(uid='original',name='pod',ownerReferences=[owner]),
               spec=dict(nodeName='node'),status=dict(phase='Succeeded',containerStatuses=[status]))
    if change=='different_pod':
        pod['metadata']['uid']='replacement'
    elif change=='different_job':
        owner['uid']='replacement'
    elif change=='restart':
        status['restartCount']=1
    elif change=='nonzero':
        term['exitCode']=1
        pod['status']['phase']='Failed'
    elif change=='missing_exit':
        status['state']={}
    if change in ('ok','nonzero'):
        assert exit_code(pod,claim,'containerd://a')==int(change=='nonzero')
    else:
        with pytest.raises(RunnerConflict):
            exit_code(pod,claim,'containerd://a')


@pytest.mark.parametrize('change', ['valid', 'entrypoint', 'scope', 'token', 'protocol', 'unsigned'])
def test_offline_enrollment(tmp_path, change):
    private, public = keypair()
    signer = fingerprint(public)
    cfg = {'Entrypoint': ['/opt/engine/run']}
    if change == 'entrypoint':
        cfg['Cmd'] = ['another-program']
    digest = image(tmp_path / 'oci', 'opt/engine/run', config=cfg)
    target = 'registry.invalid/agent@' + digest
    source = 'c' * 64
    manifest = dict(protocol='agents.events.v1', organization_id='org-a', image=target, architecture='amd64',
                    input='none', output='jsonl', entrypoint='/opt/engine/run', capabilities=['progress', 'usage'],
                    source_sha256=source, builder_id='team')
    if change == 'token':
        manifest['token'] = True
    if change == 'protocol':
        manifest['protocol'] = 'agents.events.v2'
    write(tmp_path / 'meta/manifest.json', manifest)
    root = tmp_path / 'bundle'
    release = build_airgap_bundle(root, private_key_pem=private,
                                  sources=[('engine', tmp_path / 'meta'), ('image', tmp_path / 'oci')])
    grant = dict(bundle_sha256=release['manifest_sha256'], publisher=signer, builder_id='team',
                 source_sha256=source, architecture='amd64')
    policy = dict(engines={'org-b' if change == 'scope' else 'org-a': {target: grant}},
                  publishers=[signer], reviewers=[], revoked=[], revoked_images=[])
    if change == 'unsigned':
        policy['publishers'] = []
    if change != 'valid':
        with pytest.raises(ValueError):
            enroll(root, public, policy)
        return
    entry = enroll(root, public, policy)
    check = custom_policy(entry, lambda cursor, plan: True, lambda cursor: policy)
    plan = make_plan()
    profile = plan.profile.model_copy(update={'image': target})
    plan = plan.model_copy(update={'profile': profile, 'attempt': plan.attempt.model_copy(
        update={'profile_sha256': profile.fingerprint()})})
    assert check(None, plan)
    assert not check(None, plan.model_copy(update={'attempt': plan.attempt.model_copy(
        update={'organization_id': 'org-b'})}))
    policy['revoked_images'].append(target)
    assert not check(None, plan)


READY = b'{"type":"ready","protocol":"agents.events.v1"}\n'
USAGE = b'{"type":"usage","cpu_ms":12,"peak_memory_mib":4}\n'
RESULT = b'{"type":"result","status":"completed","text":"ok"}\n'
PROGRESS = b'{"type":"progress","percent":15}\n'


def stream():
    return EngineEvents(current=lambda: True, deadline=time.monotonic() + 60)


@pytest.mark.parametrize('bad', [READY, RESULT, b'{"type":"mount"}\n', b'{}', b'x' * 17000 + b'\n',
    b'{"type":"progress","percent":true}\n', b'{"type":"progress","percent":1,"percent":2}\n'])
def test_invalid_event_closes_reader(bad):
    reader = stream()
    reader.feed(READY)
    with pytest.raises(ValueError):
        reader.feed(bad)
    with pytest.raises(ValueError):
        reader.feed(USAGE)


@pytest.mark.parametrize('exit_code,terminated', [(0, True), (1, True), (0, False), (False, True)])
def test_result_held_until_verified_exit(exit_code, terminated):
    reader = stream()
    for line in (READY, PROGRESS, USAGE):
        reader.feed(line)
    assert reader.feed(RESULT) is None
    if type(exit_code) is int and exit_code == 0 and terminated:
        assert reader.finish(exit_code, terminated=terminated).status == 'completed'
    else:
        with pytest.raises(ValueError):
            reader.finish(exit_code, terminated=terminated)


def test_stall_rate_and_revocation():
    reader = stream()
    reader.last -= 31
    with pytest.raises(ValueError):
        reader.check()
    reader = stream()
    reader.feed(READY)
    for _ in range(15):
        reader.feed(PROGRESS)
    with pytest.raises(ValueError):
        reader.feed(PROGRESS)
    reader = stream()
    reader.current = lambda: False
    with pytest.raises(ValueError):
        reader.feed(READY)


@pytest.mark.parametrize('mode', ['done', 'cancel', 'denied', 'bad-output', 'bad-exit', 'unverified'])
def test_supervisor_fences_abort_and_only_accepts_observed_exit(mode):
    import asyncio
    from runner.custom_events import supervise
    plan = make_plan()
    stops = []

    async def read():
        stream = asyncio.StreamReader(limit=16384)
        stream.feed_data(READY + USAGE + (RESULT if mode != 'bad-output' else b'{}\n'))
        if mode != 'cancel':
            stream.feed_eof()

        async def stop(target):
            stops.append(target)

        task = asyncio.create_task(supervise(plan, stream, current=lambda _: mode != 'denied',
            wait_exit=lambda _: asyncio.sleep(0, result=int(mode == 'bad-exit')),
            verify_termination=lambda _: asyncio.sleep(0, result=mode != 'unverified'), request_stop=stop))
        if mode == 'cancel':
            await asyncio.sleep(0)
            task.cancel()
        return await task

    if mode == 'done':
        assert asyncio.run(read()).text == 'ok' and not stops
    else:
        with pytest.raises(asyncio.CancelledError if mode == 'cancel' else ValueError):
            asyncio.run(read())
        assert stops == [plan]
