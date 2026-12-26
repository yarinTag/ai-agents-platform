"""Explicit administrative installation of the SQLite shared workspace tables."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3

from storage.shared_workspace import install_shared_workspace_schema, require_shared_workspace_schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path, help='explicit path to an initialized platform SQLite database')
    parser.add_argument('--apply', action='store_true', help='install the optional shared workspace schema')
    args = parser.parse_args()
    try:
        database = args.database.resolve(strict=True)
        if not database.is_file():
            raise ValueError('Select an existing platform SQLite database file.')
        mode = 'rw' if args.apply else 'ro'
        with closing(sqlite3.connect(f'{database.as_uri()}?mode={mode}', uri=True)) as conn, conn:
            conn.execute('PRAGMA foreign_keys = ON')
            conn.execute('BEGIN IMMEDIATE' if args.apply else 'BEGIN')
            for table in ('workflows', 'workflow_executions', 'workflow_step_runs', 'task_runs'):
                if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    raise ValueError('The selected file is not an initialized platform database.')
            if args.apply:
                install_shared_workspace_schema(conn)
            else:
                require_shared_workspace_schema(conn)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f'Shared workspace schema check failed: {error}\n')
    print('Shared workspace SQLite schema is installed.')


if __name__ == '__main__':
    main()
