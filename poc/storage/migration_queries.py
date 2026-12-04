"""Compose fixed profile SELECTs from trusted table/key inventory, never user SQL."""
from .configuration_migration_spec import spec


class ScopedInventory:
    def __init__(self, tables):
        self.tables = {table.name: table for table in tables}
        self.added = []

    def add(self, name, text, *, anchors=(), own=False, **kwargs):
        clauses = ['t.organization_id=?'] if own else []
        for column, parent, key in anchors:
            source = self.tables[parent].query
            clauses.append(f't.{column} IN (SELECT scoped.{key} FROM ({source}) scoped)')
        if not clauses or name in self.tables:
            raise ValueError('Fixed scoped inventory requires unique names and ownership anchors.')
        table = spec(name, text, query=f'SELECT t.* FROM {name} t WHERE ' + ' OR '.join(clauses), **kwargs)
        self.tables[name] = table
        self.added.append(table)
        return table
