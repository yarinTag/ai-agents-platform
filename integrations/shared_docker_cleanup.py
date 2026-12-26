"""Retire an exact journaled Docker resource and record positive absence."""
import subprocess

from storage.shared_workspace_docker import OWNER_LABEL
from workflows.repo_sandbox import _docker


def retire_known_resource(journal, record):
    kind, identity = record['kind'], record['docker_id']
    if record['state'] != 'CREATED' or not identity:
        raise ValueError('The outcome of shared Docker creation remains unknown.')
    if kind == 'container':
        remove = ['container', 'rm', '--force', identity]
        listing = ['container', 'ls', '--all']
    elif kind == 'network':
        remove = ['network', 'rm', identity]
        listing = ['network', 'ls']
    else:
        raise ValueError('Invalid shared Docker resource kind.')
    try:
        _docker(remove, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass  # Exact absence below, rather than the remove response, settles it.
    result = _docker([*listing, '--quiet', '--no-trunc', '--filter', f'id={identity}'], timeout=10)
    if result.returncode != 0 or result.stdout.strip():
        raise ValueError('Shared Docker resource removal could not be confirmed.')
    journal.removed(record['name'], identity)


def retire_attempt_resources(journal):
    """Containers precede networks, and uncertain creates retain their fence."""
    unknown = False
    for record in journal.pending():
        if record['state'] == 'CREATING':
            unknown = True
            continue
        retire_known_resource(journal, record)
    if unknown:
        raise ValueError('The outcome of shared Docker creation remains unknown.')


def recover_attempt_resources(journal):
    """Recover exact observed creates. An absent uncertain create stays fenced."""
    for record in journal.pending():
        if record['state'] != 'CREATING':
            continue
        kind, target = record['kind'], record['name']
        collection = ['container', 'ls', '--all'] if kind == 'container' else ['network', 'ls']
        name_field = '{{.Names}}' if kind == 'container' else '{{.Name}}'
        result = _docker([*collection, '--no-trunc', '--format', '{{.ID}} ' + name_field,
                          '--filter', f'label={OWNER_LABEL}={journal.owner_label}'], timeout=10)
        if result.returncode != 0:
            raise ValueError('Shared Docker identity could not be observed.')
        matches = []
        for line in result.stdout.splitlines():
            identity, _, name = line.partition(' ')
            if name == target:
                matches.append(identity)
        if len(matches) == 1:
            journal.created(target, matches[0])
    retire_attempt_resources(journal)
