import { test } from 'node:test';
import assert from 'node:assert/strict';
import { removeSharedWorkspaceRole, setSharedWorkspaceRole } from '../src/components/workflows/sharedWorkspaceDefinition.ts';

function step(params) {
  return Object.freeze({ key: 'check', name: 'Check', agent_id: 'agent', prompt_template: 'Check files',
    depends_on: Object.freeze(['edit']), params: Object.freeze(params) });
}

test('reselecting a saved role preserves verification and approval configuration', () => {
  for (const shared of [
    { role: 'verify', source_step: 'edit', command: ['python', '-m', 'pytest'] },
    { role: 'publish', approval_step: 'approve' },
    { role: 'edit' },
  ]) {
    const original = step({ shared_workspace: Object.freeze(shared), extra: 'keep' });
    assert.equal(setSharedWorkspaceRole(original, shared.role), original);
  }
});

test('removing a role or disabling shared mode preserves the explicit execution backend', () => {
  for (const execution_backend of ['direct_api', 'claude_code', 'codex_cli']) {
    const original = step({ shared_workspace: { role: 'edit' }, execution_backend, extra: { keep: true } });
    const updated = removeSharedWorkspaceRole(original);
    assert.deepEqual(updated.params, { execution_backend, extra: { keep: true } });
    assert.equal(original.params.shared_workspace.role, 'edit');
    assert.equal(updated.depends_on, original.depends_on);
    assert.deepEqual([original].map(removeSharedWorkspaceRole), [updated]);
  }
});

test('changing to publication removes the engine and obsolete verifier fields only', () => {
  const original = step({ execution_backend: 'direct_api', extra: 'keep',
    shared_workspace: { role: 'verify', source_step: 'edit', command: ['check'] } });
  const updated = setSharedWorkspaceRole(original, 'publish');
  assert.deepEqual(updated.params, { extra: 'keep', shared_workspace: { role: 'publish' } });
  assert.equal(original.params.shared_workspace.source_step, 'edit');
  assert.equal(original.params.execution_backend, 'direct_api');
});

test('assigning an AI role preserves explicit engines and defaults only when absent', () => {
  for (const role of ['edit', 'verify']) {
    assert.equal(setSharedWorkspaceRole(step({ extra: 'keep' }), role).params.execution_backend, 'claude_code');
    const updated = setSharedWorkspaceRole(step({ execution_backend: 'direct_api',
      shared_workspace: { role: 'publish', approval_step: 'approve' } }), role);
    assert.deepEqual(updated.params, { execution_backend: 'direct_api', shared_workspace: { role } });
  }
});

test('removing an absent role preserves a legacy step by identity', () => {
  const original = step({ execution_backend: 'direct_api', workspace: { repository: 'owner/repo' } });
  assert.equal(removeSharedWorkspaceRole(original), original);
});

test('undefined params remain removable and can receive a new role', () => {
  const original = Object.freeze({ ...step({}), params: undefined });
  assert.equal(removeSharedWorkspaceRole(original), original);
  assert.deepEqual(setSharedWorkspaceRole(original, 'edit').params,
    { execution_backend: 'claude_code', shared_workspace: { role: 'edit' } });
});

test('verify to edit removes verifier-only fields and preserves the engine', () => {
  const original = step({ execution_backend: 'direct_api', extra: 'keep',
    shared_workspace: { role: 'verify', source_step: 'editor', command: ['check'] } });
  assert.deepEqual(setSharedWorkspaceRole(original, 'edit').params,
    { execution_backend: 'direct_api', extra: 'keep', shared_workspace: { role: 'edit' } });
  assert.equal(original.params.shared_workspace.source_step, 'editor');
});
