"""Operator-only OIDC activation for an existing, authorized local database."""
import re
import time

from .audit import AuditRepository


def require_current(conn, cfg):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='oidc_installation'").fetchone():
        raise ValueError('Installation identity is not active.')
    row = conn.execute('SELECT * FROM oidc_installation WHERE id=1').fetchone()
    if (not row or row['digest'] != cfg.digest() or row['revision'] != cfg.revision
            or row['organization_id'] != cfg.organization_id or row['installation_id'] != cfg.installation_id
            or row['activated'] > time.time() or (row['expires'] and row['expires'] <= time.time())):
        raise ValueError('Installation identity is no longer active.')
    return row['expires']


def activate(conn, cfg, *, actor, ticket, previous, recovery=False, first_admin=None):
    """The caller is a trusted local operator. Never expose this as a user API."""
    if not all(isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9_.@-]{1,128}', v) for v in (actor, ticket)):
        raise ValueError('Operator identity and change ticket required.')
    conn.execute('BEGIN IMMEDIATE')
    conn.execute("""CREATE TABLE IF NOT EXISTS oidc_installation (
        id INTEGER PRIMARY KEY CHECK(id=1), installation_id TEXT NOT NULL, organization_id TEXT NOT NULL,
        revision INTEGER NOT NULL, digest TEXT NOT NULL, activated INTEGER NOT NULL, expires INTEGER)""")
    prior = conn.execute('SELECT * FROM oidc_installation WHERE id=1').fetchone()
    if prior:
        if (first_admin or prior['installation_id'] != cfg.installation_id
                or prior['organization_id'] != cfg.organization_id or previous != prior['digest']
                or cfg.revision <= prior['revision']):
            raise ValueError('Installation or prior revision mismatch.')
    elif previous != 'initial' or recovery:
        raise ValueError('Initial enrollment required.')
    org = cfg.organization_id
    if first_admin:
        slug, name, email = first_admin
        if (len(cfg.subjects) != 1 or not re.fullmatch('[a-z0-9-]{1,63}', slug)
                or not name.strip() or len(name) > 120 or not re.fullmatch(r'[^@\s]+@[^@\s]+', email)
                or conn.execute('SELECT 1 FROM users WHERE organization_id=?', (org,)).fetchone()):
            raise ValueError('Bootstrap requires a new organization and a single admin binding.')
        conn.execute('INSERT INTO organizations(id,name,slug) VALUES (?,?,?)', (org, name, slug))
        conn.execute("""INSERT INTO users(id,organization_id,email,full_name,role,status,password_hash)
                      VALUES (?,?,?,?,'ORG_ADMIN','ACTIVE',NULL)""",
                     (next(iter(cfg.subjects.values())), org, email.lower(), 'Installation administrator'))
    active_admin = False
    for user_id in cfg.subjects.values():
        row = conn.execute('SELECT status,role FROM users WHERE organization_id=? AND id=?', (org, user_id)).fetchone()
        if not row:
            raise ValueError('Unknown account in installation profile.')
        active_admin |= row['status'] == 'ACTIVE' and row['role'] == 'ORG_ADMIN'
    if not active_admin or (recovery and len(cfg.subjects) != 1):
        raise ValueError('An active administrator binding is required. Recovery allows only that administrator.')
    now = int(time.time())
    expires = now + 900 if recovery else None
    conn.execute('INSERT OR REPLACE INTO oidc_installation VALUES (1,?,?,?,?,?,?)',
                 (cfg.installation_id, org, cfg.revision, cfg.digest(), now, expires))
    action = 'recovery' if recovery else 'rotate' if prior else 'bootstrap'
    AuditRepository(None).log_audit('oidc.' + action, actor, 'organization', org,
        details={'change': ticket, 'revision': cfg.revision, 'digest': cfg.digest(), 'previous': previous,
                 'expires': expires, 'installation': cfg.installation_id}, connection=conn)
    return {'action': action, 'revision': cfg.revision, 'digest': cfg.digest(), 'expires': expires}
