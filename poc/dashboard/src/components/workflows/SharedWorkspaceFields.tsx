import { Alert, Card, Form, Select, Space, Switch, Typography } from 'antd';
import { useSharedWorkspaceText } from '../../i18n/sharedWorkspace';
import { removeSharedWorkspaceRole, setSharedWorkspaceRole } from './sharedWorkspaceDefinition';
import { SharedVerifierCommand } from './SharedVerifierCommand';
import { RepositoryBranchSelect } from './RepositoryBranchSelect';
import type { useWorkflowBuilder } from './useWorkflowBuilder';
import type { SharedWorkspaceRole, WorkflowStep } from './workflowBuilderTypes';

type RoleChoice = SharedWorkspaceRole | 'none';

function conflictingStep(step: WorkflowStep) {
  return Boolean(step.condition || step.mcp_servers?.length || [
    'workspace', 'channel_action', 'human_approval', 'dag_approval', 'required_outcome', 'reviewerAgentId',
  ].some(key => step.params?.[key] != null));
}

export function SharedWorkspaceFields({ model }: { model: ReturnType<typeof useWorkflowBuilder> }) {
  const text = useSharedWorkspaceText();
  const { sharedWorkspace, handleSharedWorkspaceChange, handleUpdateStep, steps } = model;
  const connectorOptions = (model.workspaceCatalog?.connectors || []).filter(item => item.provider === 'github'
    && ['clone_repository', 'open_pull_request'].every(operation => item.workspace_operations?.includes(operation)));
  const selected = connectorOptions.find(item => item.id === sharedWorkspace?.connector_id);
  const editors = steps.filter(step => step.params?.shared_workspace?.role === 'edit');
  const choices: { value: RoleChoice; label: string }[] = [
    { value: 'none', label: text.none }, { value: 'edit', label: text.edit },
    { value: 'verify', label: text.verify }, { value: 'publish', label: text.publish },
  ];

  function changeRole(step: WorkflowStep, index: number, role: RoleChoice) {
    const updated = role === 'none' ? removeSharedWorkspaceRole(step) : setSharedWorkspaceRole(step, role);
    if (updated !== step) handleUpdateStep(index, { params: updated.params });
  }

  return <Card title={text.title} size="small" style={{ marginBottom: 16 }}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Space>
        <Switch aria-label={text.enabled} checked={Boolean(sharedWorkspace)}
          onChange={checked => handleSharedWorkspaceChange(checked ? {
            version: 1, connector_id: '', repository: '',
          } : null)} />
        <Typography.Text>{text.enabled}</Typography.Text>
      </Space>
      {sharedWorkspace && <>
        <Alert type="info" message={text.waiting} />
        {model.workspaceCatalogError && <Alert type="warning" message={text.catalog} />}
        {model.definitionError && <Alert type="error" message={text.invalid}
          description={model.sharedValidation} />}
        <Form layout="vertical" component={false}>
          <Form.Item label={text.connector}>
            <Select aria-label={text.connector} value={sharedWorkspace.connector_id || undefined}
              loading={model.resourcesLoading}
              options={connectorOptions.map(item => ({ value: item.id, label: item.name }))}
              onChange={connector_id => handleSharedWorkspaceChange({ ...sharedWorkspace, connector_id, repository: '', ref: null })} />
          </Form.Item>
          <Form.Item label={text.repository}>
            <Select aria-label={text.repository} value={sharedWorkspace.repository || undefined}
              disabled={!selected} options={(selected?.repositories || []).map(value => ({ value, label: value }))}
              onChange={repository => handleSharedWorkspaceChange({ ...sharedWorkspace, repository, ref: null })} />
          </Form.Item>
          <Form.Item label={text.branch}>
            <RepositoryBranchSelect
              key={JSON.stringify([model.effectiveDepartmentId, sharedWorkspace.connector_id, sharedWorkspace.repository])}
              connectorId={sharedWorkspace.connector_id} repository={sharedWorkspace.repository}
              departmentId={model.effectiveDepartmentId} label={text.branch} value={sharedWorkspace.ref}
              onChange={ref => handleSharedWorkspaceChange({ ...sharedWorkspace, ref })} />
          </Form.Item>
          <Typography.Title level={5}>{text.roles}</Typography.Title>
          {steps.map((step, index) => {
            const use = step.params?.shared_workspace;
            const role = use?.role || 'none';
            const conflicting = conflictingStep(step);
            return <Form.Item key={step.key} label={step.name || step.key}
              extra={conflicting ? text.conflicts : undefined}>
              <Space wrap>
                <Select<RoleChoice> aria-label={step.name || step.key} value={role} options={choices.map(choice => ({
                  ...choice, disabled: conflicting && choice.value !== 'none',
                }))} onChange={value => changeRole(step, index, value)} />
                {role === 'verify' && <Select aria-label={text.editor} placeholder={text.editor} value={use?.source_step}
                  options={editors.map(item => ({ value: item.key, label: item.name || item.key }))}
                  onChange={source_step => handleUpdateStep(index, {
                    depends_on: Array.from(new Set([...(step.depends_on ?? []), source_step])),
                    params: { ...step.params, shared_workspace: { ...use, role: 'verify', source_step } },
                  })} />}
                {role === 'verify' && <SharedVerifierCommand key={JSON.stringify(use?.command ?? null)}
                  value={use?.command} onApply={command => {
                    const params: NonNullable<WorkflowStep['params']> = {
                      ...step.params, shared_workspace: { ...use, role: 'verify', command },
                    };
                    if (command) delete params.execution_backend;
                    handleUpdateStep(index, { params });
                  }} />}
                {role === 'publish' && <Select aria-label={text.approvalStep} placeholder={text.approvalStep}
                  allowClear value={use?.approval_step}
                  options={steps.filter(item => item.params?.dag_approval
                    && item.params.dag_approval.mode !== 'CONTINUATION').map(item => ({
                    value: item.key, label: item.name || item.key,
                  }))}
                  onChange={approval_step => handleUpdateStep(index, {
                    params: { ...step.params, shared_workspace: { role: 'publish', approval_step } },
                  })} />}
                {(role === 'edit' || role === 'verify') && !use?.command && <Select aria-label={text.backend}
                  value={typeof step.params?.execution_backend === 'string' ? step.params.execution_backend : 'inherit'}
                  options={[{ value: 'inherit', label: text.inherit }, { value: 'claude_code', label: 'Claude Code' },
                    { value: 'direct_api', label: 'Direct API' }]}
                  onChange={value => {
                    const params: NonNullable<WorkflowStep['params']> = { ...step.params };
                    if (value === 'inherit') delete params.execution_backend;
                    else params.execution_backend = value;
                    handleUpdateStep(index, { params });
                  }} />}
              </Space>
            </Form.Item>;
          })}
        </Form>
      </>}
    </Space>
  </Card>;
}
