"""Read-only PostgreSQL authority and TLS checks for the pilot init container."""
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
from urllib.parse import urlsplit

from storage.backend_selection import resolve_storage_backend, verify_active_authority


def check_mounts(root, ca, dsn):
    from psycopg2.extensions import parse_dsn

    config = resolve_storage_backend()
    if config.backend != 'postgres' or config.target_dsn_file != dsn or config.profile != 'workflow-history':
        raise ValueError('Expected a pinned workflow-history PostgreSQL authority')
    if ca.stat().st_size > 196608 or b'PRIVATE KEY' in ca.read_bytes():
        raise ValueError('Invalid public CA bundle')
    context = ssl.create_default_context(cafile=str(ca))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if dsn.stat().st_size > 4096:
        raise ValueError('Invalid DSN size')
    options = parse_dsn(dsn.read_text(encoding='utf-8').strip())
    if (options.get('host') != os.getenv('PLATFORM_DATABASE_HOST') or 'hostaddr' in options
            or options.get('port', '5432') != '5432' or ',' in options.get('host', '')
            or options.get('gssencmode', 'disable') != 'disable'):
        raise ValueError('Expected a single pinned PostgreSQL endpoint')
    if (options.get('sslmode') != 'verify-full' or options.get('sslrootcert') != str(ca)
            or not options.get('host') or options['host'].startswith('/') or 'service' in options):
        raise ValueError('Require PostgreSQL hostname and verify-full with the mounted CA')
    with tempfile.TemporaryFile(dir=root) as check:
        check.write(b'preflight')
        check.flush()
        os.fsync(check.fileno())
    return config, context


def main():
    phase = 'CA, PostgreSQL configuration and tenant volume'
    try:
        config, context = check_mounts(Path('/var/lib/agents-platform'),
                                       Path(os.environ['PLATFORM_CUSTOM_CA_BUNDLE']),
                                       Path('/etc/agents-platform/postgres.dsn'))
        phase = 'PostgreSQL connectivity and staged authority'
        verify_active_authority(config)
        from storage.postgres_installation import InstalledPostgres
        phase = 'PostgreSQL live authority and recovery epoch'
        InstalledPostgres(config).ready()
        phase = 'RabbitMQ TLS endpoint'
        url = urlsplit(os.environ['RABBITMQ_URL'])
        from deploy.private_transport import broker_tls
        context = broker_tls(os.environ['RABBITMQ_URL'])
        with socket.create_connection((url.hostname, url.port or 5671), timeout=5) as sock:
            with context.wrap_socket(sock, server_hostname=url.hostname):
                pass
    except Exception:
        print(f'Preflight blocked. Check {phase}.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
