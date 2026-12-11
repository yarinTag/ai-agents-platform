"""Project the host-owned connector inventory into a model or an SDK proxy."""
import asyncio
import hashlib
import json
import re

from integrations.tool_definitions import ToolAccessError, operation_effect
from integrations.tool_executor import WorkflowToolExecutor
from .completion_validation import redact_candidate

SDK_PREFIX = 'mcp__platform__'
MAX_RESULT_BYTES = 30_000
CALL_TIMEOUT = 45
SECRET_FIELD = re.compile(r'^(?:api[_-]?key|(?:access|bot)[_-]?token|token|password|secret|authorization|private[_-]?key)$', re.I)


def redact_result(value, secrets):
    if isinstance(value, dict):
        return {key: '[REDACTED]' if SECRET_FIELD.fullmatch(key) else redact_result(item, secrets)
                for key, item in value.items()}
    if isinstance(value, list):
        return [redact_result(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, '[REDACTED]')
        return redact_candidate(value)
    return value


class MCPBridge:
    def __init__(self, db, task_id, *, hosted=False):
        self.executor = WorkflowToolExecutor(db, task_id)
        self.hosted = hosted
        self.aliases = {}
        for name, entry in self.executor.entries.items():
            if hosted and operation_effect(entry['provider'], entry['operation']) != 'read':
                raise ToolAccessError('Hosted connector tasks require an entirely read-only tool inventory.')
            # Stable aliases avoid SDK/API length limits and retain original audit tool IDs.
            digest = hashlib.sha256(name.encode()).hexdigest()[:20]
            alias = f"{SDK_PREFIX}{entry['operation'][:27]}_{digest}" if hosted else name
            if alias in self.aliases:
                raise ToolAccessError('Duplicate tool identity in the connector scope.')
            self.aliases[alias] = name
        if hosted and not self.aliases:
            raise ToolAccessError('Hosted connector tasks require at least one authorized tool.')

    @property
    def scope(self):
        return self.executor.scope

    def inventory(self):
        inventory = {tool['name']: tool for tool in self.executor.inventory()}
        return [{**inventory[name], 'name': alias} for alias, name in self.aliases.items()]

    def verify_completion(self):
        self.executor.verify_completion()

    def call(self, alias, arguments):
        if alias not in self.aliases or not isinstance(arguments, dict):
            raise ToolAccessError('Tool is not in the authorized MCP inventory.')
        name = self.aliases[alias]
        entry = self.executor.entries[name]
        connector = self.executor.db.get_mcp_connector(entry['connector_id'])
        configuration = (connector.configuration or {}) if connector else {}
        secrets = sorted({value.strip() for key, value in configuration.items()
            if isinstance(value, str) and len(value.strip()) >= 4
            and (SECRET_FIELD.fullmatch(key) or 'access_token' in key.casefold() or key == 'personal_access_token')},
            key=len, reverse=True)
        output = self.executor.call(name, arguments)
        encoded = json.dumps(redact_result(output, secrets), ensure_ascii=False)
        if self.hosted and len(encoded.encode()) > MAX_RESULT_BYTES:
            raise ToolAccessError('Tool result exceeds the hosted context limit. Request a smaller read.')
        return encoded

    async def call_direct(self, alias, arguments):
        # The executor retains its audited identity if transport outlives the caller.
        try:
            return await asyncio.wait_for(asyncio.to_thread(self.call, alias, arguments), timeout=CALL_TIMEOUT)
        except TimeoutError:
            raise ToolAccessError('Connector call exceeded its time limit. The outcome may be unknown.') from None
