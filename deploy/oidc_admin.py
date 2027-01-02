"""Activate an OIDC installation without starting the application or importing persistence."""
import argparse
import json
from pathlib import Path
import sqlite3

from deploy.oidc_profile import profile
from storage.backend_selection import resolve_storage_backend
from storage.connection import ConnectionStore
from storage.oidc_installation import activate
from storage.source_authority import configured_source_authority


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path)
    parser.add_argument('--operator', required=True)
    parser.add_argument('--ticket', required=True)
    parser.add_argument('--previous', required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--first-admin', nargs=3, metavar=('SLUG', 'ORG_NAME', 'EMAIL'))
    group.add_argument('--recovery', action='store_true')
    args = parser.parse_args(argv)
    try:
        cfg = profile()
        path = args.database
        if path is None:
            from storage.postgres_oidc import PostgresIdentityStore
            selection = resolve_storage_backend()
            if selection.backend != 'postgres' or args.first_admin:
                raise ValueError('PostgreSQL enrollment requires a migrated personal administrator.')
            result = PostgresIdentityStore(selection).activate_identity(cfg, actor=args.operator,
                ticket=args.ticket, previous=args.previous, recovery=args.recovery)
            print(json.dumps(result))
            return 0
        if not path.is_absolute() or not path.is_file() or path.is_symlink():
            raise ValueError('Expected existing local database.')
        selection = resolve_storage_backend(path)
        if selection.backend != 'sqlite' or selection.organization_id not in (None, cfg.organization_id):
            raise ValueError('Wrong storage authority.')

        def missing():
            raise ValueError('Missing database.')

        store = ConnectionStore(path, missing, external_authority=configured_source_authority(path))
        with store.connect() as conn:
            result = activate(conn, cfg, actor=args.operator, ticket=args.ticket, previous=args.previous,
                              first_admin=args.first_admin, recovery=args.recovery)
        print(json.dumps(result))
        return 0
    except (ValueError, OSError, RuntimeError, sqlite3.Error):
        parser.exit(1, 'Activation refused. Verify storage authority, profile, subject bindings and previous digest.\n')


if __name__ == '__main__':
    raise SystemExit(main())
