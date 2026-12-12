"""Workflow resource identities rendered from scalar trigger values only."""
import hashlib
import json
import re
from dataclasses import dataclass
from urllib.parse import quote

import yaml

_FIELD = re.compile(r'\{\{\s*trigger\.([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*){0,7})\s*\}\}')


class ResourceBusy(ValueError):
    """A different execution owns this resource."""


@dataclass(frozen=True)
class LockPolicy:
    template: str
    debounce_seconds: int

    def resource_key(self, trigger):
        def render(field):
            value = trigger
            for part in field.group(1).split('.'):
                value = value.get(part) if isinstance(value, dict) else None
            if type(value) not in (str, int) or (isinstance(value, str) and (not value or len(value) > 160)):
                raise ValueError('Lock key requires a nonempty string or integer at each trigger field.')
            return str(value)

        value = _FIELD.sub(lambda field: quote(render(field), safe='/-._'), self.template)
        # Substitutions cannot inject literal key separators such as colons.
        return hashlib.sha256(value.encode()).hexdigest()


def parse_lock_policy(definition):
    template = definition.get('lock_key')
    debounce = definition.get('debounce_seconds', 0)
    if type(debounce) is not int or not 0 <= debounce <= 300:
        raise ValueError('debounce_seconds must be an integer from 0 to 300.')
    if template is None:
        if debounce:
            raise ValueError('debounce_seconds requires a lock_key.')
        return None
    if (not isinstance(template, str) or not template.strip() or len(template) > 240
            or any(char in _FIELD.sub('', template) for char in '{}"\x00\r\n')):
        raise ValueError('lock_key requires a bounded template with optional {{trigger.field}} placeholders.')
    if definition.get('shared_workspace'):
        raise ValueError('Resource locks cannot be combined with shared workspace ownership.')
    return LockPolicy(template, debounce)


def policy_for(workflow):
    try:
        definition = json.loads(workflow.definition_json)
    except ValueError:
        try:
            definition = yaml.safe_load(workflow.definition_json)
        except yaml.YAMLError:
            return None
    return parse_lock_policy(definition) if isinstance(definition, dict) else None
