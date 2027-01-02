"""Disposable FastAPI/SQLite sign-in checks. No IdP, network or developer database."""
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.dependencies import get_db_manager
from backend.router_registry import register_routers
from backend.security import installation_oidc as oidc
from backend.security.tokens import create_access_token
from tests.test_oidc_and_airgap import _rsa_keypair_and_jwks, _seed_org_and_users, _sign_rs256, _self_signed_ca_pem

BASE = '/api/v1/auth/'
ORIGIN = 'https://platform.example.test'


@pytest.fixture
def site(tmp_path, monkeypatch):
    db, org, admin, member = _seed_org_and_users(tmp_path)
    key, jwks = _rsa_keypair_and_jwks('site')
    path = tmp_path / 'profile.json'
    config = dict(installation_id='pilot', organization_id=org.id, client_id='web',
        issuer='https://idp.example.test', authorization_endpoint='https://idp.example.test/authorize',
        token_endpoint='https://idp.example.test/token', address='10.1.2.3', redirect_uri=ORIGIN + '/',
        ca_pem=_self_signed_ca_pem().decode(), jwks=jwks, revision=1,
        subjects={'employee': member.id, 'first-admin': admin.id}, required_group='platform')
    path.write_text(json.dumps(config))
    monkeypatch.setenv('PLATFORM_INSTALLATION_ID', 'pilot')
    monkeypatch.setenv('PLATFORM_OIDC_PROFILE', str(path))
    from deploy.oidc_admin import main
    assert main(['--database', str(db.db_path), '--operator', 'ops', '--ticket', 'initial-1',
                 '--previous', 'initial']) == 0
    app = FastAPI()
    register_routers(app)
    app.dependency_overrides[get_db_manager] = lambda: db
    with TestClient(app, base_url=ORIGIN, headers={'origin': ORIGIN}) as client:
        yield client, db, member, key, path, config


def test_guarded_browser_start_and_single_use_state(site):
    client, db, member, _, _, config = site
    assert client.get(BASE + 'oidc/status').json() == {'enabled': True}
    for url in ('login', 'org-register', '../invitations/accept'):
        assert client.post(BASE + url, json={}).status_code == 403
    assert client.post(BASE + 'oidc/start', headers={'origin': 'https://other.test'}).status_code == 403
    start = client.post(BASE + 'oidc/start')
    assert start.status_code == 200, start.text
    assert 'HttpOnly' in start.headers['set-cookie'] and 'Secure' in start.headers['set-cookie']
    query = parse_qs(urlsplit(start.json()['authorization_url']).query)
    cookie = start.cookies['__Host-platform-oidc']
    cfg = oidc.profile()
    assert query['redirect_uri'] == [config['redirect_uri']]
    assert query['code_challenge_method'] == ['S256']
    state = query['state'][0]
    assert client.post(BASE + 'oidc/finish', json={'code': 'unused', 'state': 'oidc.' + 'a'*43}).status_code == 401
    flow = oidc.consume(db, cfg, cookie, state)
    expected = base64.urlsafe_b64encode(hashlib.sha256(flow['verifier'].encode()).digest()).decode().rstrip('=')
    assert query['code_challenge'] == [expected] and query['nonce'] == [flow['nonce']]
    with pytest.raises(ValueError):
        oidc.consume(db, cfg, cookie, state)
    assert client.get(BASE + 'me', headers={'Authorization': 'Bearer ' + cookie}).status_code == 401


@pytest.mark.parametrize('change', ['subject', 'group', 'nonce', 'clock', 'disabled', 'rotation', 'valid'])
def test_installation_binding_and_session_revocation(site, change):
    client, db, member, key, path, config = site
    cfg = oidc.profile()
    url, cookie = oidc.begin(cfg)
    state = parse_qs(urlsplit(url).query)['state'][0]
    flow = oidc.consume(db, cfg, cookie, state)
    now = int(time.time())
    claims = dict(iss=cfg.issuer, aud=cfg.client_id, sub='employee', nonce=flow['nonce'], groups=['platform'],
                  email='admin@acme.example', role='ORG_ADMIN', iat=now, exp=now + 3600)
    if change == 'subject':
        claims['sub'] = 'someone-else'
    if change == 'group':
        claims['groups'] = ['admins']
    if change == 'nonce':
        claims['nonce'] = 'different'
    if change == 'clock':
        claims['iat'] += 300
    if change == 'disabled':
        db.update_user(member.id, status='DISABLED')
    if change == 'rotation':
        path.write_text(json.dumps({**config, 'revision': 2}))
    token = _sign_rs256(key, {'alg': 'RS256', 'kid': 'site'}, claims)
    if change != 'valid':
        with pytest.raises((ValueError, PermissionError)):
            oidc.resolve(db, cfg, flow, token)
        return
    user, expiry = oidc.resolve(db, cfg, flow, token)
    assert user.role == 'MEMBER' and user.id == member.id and expiry <= int(time.time()) + 900
    payload = dict(sub=member.id, org_id=cfg.organization_id, exp=expiry)
    def read():
        return client.get(BASE + 'me', headers={'Authorization': 'Bearer ' + create_access_token(payload)})
    assert read().status_code == 401
    payload['oidc_profile'] = cfg.digest()
    assert read().status_code == 200
    path.write_text(json.dumps({**config, 'revision': 2}))
    assert read().status_code == 401
    payload['oidc_profile'] = oidc.profile().digest()
    assert read().status_code == 401
    from deploy.oidc_admin import main
    assert main(['--database', str(db.db_path), '--operator', 'ops', '--ticket', 'rotate-1',
                 '--previous', cfg.digest()]) == 0
    assert read().status_code == 200
    db.update_user(member.id, status='DISABLED')
    assert read().status_code == 401


@pytest.mark.parametrize('field,value', [('ca_pem', 'broken'), ('address','8.8.8.8'),
    ('token_endpoint','https://other.test/token'), ('installation_id','different')])
def test_broken_trust_never_falls_back(site, field, value):
    client, _, _, _, path, config = site
    path.write_text(json.dumps({**config, field: value}))
    assert client.post(BASE + 'oidc/start').status_code == 503
    assert client.post(BASE + 'login', json={}).status_code == 403


def test_missing_profile_does_not_restore_password_or_service_login(site, monkeypatch):
    client, *_ = site
    monkeypatch.delenv('PLATFORM_OIDC_PROFILE')
    assert client.get(BASE + 'oidc/status').json()['enabled']
    assert client.post(BASE + 'login', json={}).status_code == 403
    assert client.post(BASE + 'oidc/start').status_code == 503


def test_operator_recovery_expires_and_old_profile_stays_revoked(site):
    from deploy.oidc_admin import main
    client, db, _, _, path, config = site
    args = ['--database', str(db.db_path), '--operator', 'custodian', '--ticket', 'recovery-1',
            '--previous', oidc.profile().digest(), '--recovery']
    path.write_text(json.dumps({**config, 'revision': 2}))
    with pytest.raises(SystemExit):
        main(args)
    path.write_text(json.dumps({**config, 'revision': 2,
                                'subjects': {'recovery': config['subjects']['first-admin']}}))
    assert main(args) == 0
    assert client.post(BASE + 'oidc/start').status_code == 200
    with pytest.raises(SystemExit):
        main(args)
    with db._get_connection() as conn:
        row = conn.execute('SELECT activated,expires FROM oidc_installation').fetchone()
        assert row['expires'] - row['activated'] == 900
        conn.execute('UPDATE oidc_installation SET expires=1')
        events = conn.execute("SELECT details FROM audit_logs WHERE action='oidc.recovery'").fetchall()
        assert len(events) == 1 and 'BEGIN CERTIFICATE' not in events[0][0]
    assert client.post(BASE + 'oidc/start').status_code == 503
    path.write_text(json.dumps(config))
    assert client.post(BASE + 'oidc/start').status_code == 503


def test_first_admin_bootstrap_atomic_and_passwordless(site):
    from persistence import DatabaseManager
    from deploy.oidc_admin import main
    _, _, _, _, path, config = site
    target = DatabaseManager(str(path.parent / 'bootstrap.db'))
    args = ['--database', str(target.db_path), '--operator', 'ops', '--ticket', 'initial',
            '--previous', 'initial', '--first-admin', 'pilot', 'Pilot', 'first@example.test']
    path.write_text(json.dumps({**config, 'organization_id': 'org-pilot', 'subjects': {'first': 'user-pilot'}}))
    with target._get_connection() as conn:
        conn.execute("""CREATE TRIGGER deny_bootstrap BEFORE INSERT ON audit_logs
                     BEGIN SELECT RAISE(ABORT,'no audit'); END""")
    with pytest.raises(SystemExit):
        main(args)
    assert target.get_organization('org-pilot') is None
    with target._get_connection() as conn:
        conn.execute('DROP TRIGGER deny_bootstrap')
    assert main(args) == 0
    user = target.get_user('user-pilot')
    assert user.role == 'ORG_ADMIN' and user.password_hash is None and user.organization_id == 'org-pilot'
    with pytest.raises(SystemExit):
        main(args)
