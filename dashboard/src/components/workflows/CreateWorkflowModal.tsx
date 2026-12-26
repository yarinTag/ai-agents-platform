import { ResourceWarning } from '../common/ResourceWarning';
import React from 'react';
import { Alert, Collapse, Modal, Form, Input, Button, Checkbox, Radio, Space } from 'antd';
import { FileTextOutlined, GithubOutlined, FolderOpenOutlined } from '@ant-design/icons';

import type { CreateWorkflowModalProps } from './workflowBuilderTypes';
import { useWorkflowBuilder } from './useWorkflowBuilder';
import { WorkflowGeneratorPanel } from './WorkflowGeneratorPanel';
import { WorkflowDiagramPanel } from './WorkflowDiagramPanel';
import { WorkflowStepsPanel } from './WorkflowStepsPanel';
import { WorkflowYamlPanel } from './WorkflowYamlPanel';
import { ChannelTriggerPanel } from './ChannelTriggerPanel';
import { useChannelTriggersText } from '../../i18n/channelTriggers';
export type { WorkflowStep, AttachedSkill } from './workflowBuilderTypes';

export const CreateWorkflowModal: React.FC<CreateWorkflowModalProps> = (props) => {
  const model = useWorkflowBuilder(props);
  const triggerText = useChannelTriggersText();
  const {
    open, onClose, activeTab, setActiveTab, saving,
    workflow, formatting, definitionError, yamlContent, yamlDirty, changeSummary, setChangeSummary,
    createSkillModalOpen, setCreateSkillModalOpen, newSkillForm, creatingSkill,
    handleCreateNewSkill, handleSaveWorkflow,
  } = model;
  if (!open) return null;

  const title = workflow ? 'Edit workflow' : 'Create workflow';
  const actions = (
    <Space wrap>
      <Button onClick={onClose} disabled={saving}>Cancel</Button>
      <Button type="primary" loading={saving}
        disabled={formatting || model.generating || definitionError || yamlDirty || !yamlContent.trim() ||
          !model.workflowName.trim() || !model.steps.length || model.resourcesUnavailable}
        onClick={handleSaveWorkflow}>
        {workflow ? 'Save changes' : 'Save as inactive'}
      </Button>
    </Space>
  );

  const editor = (
    <>
      <ResourceWarning errors={[model.connectorError, model.skillsError, model.repositoryError]} onRetry={model.reloadResources} />
      {definitionError && <Alert type="error" showIcon message="Review the workflow definition before saving." style={{ marginBottom: 12 }} />}
      <div hidden={yamlDirty}>
        <WorkflowStepsPanel model={model} />
        {workflow && <Input style={{ marginBottom: 16 }} aria-label="Change note" placeholder="Change note (optional)" maxLength={500}
          value={changeSummary} onChange={event => setChangeSummary(event.target.value)} />}
      </div>
      <Collapse accordion activeKey={[activeTab]} onChange={keys => {
        if (!yamlDirty && !formatting && !model.generating) setActiveTab(keys[0] || '');
      }} items={[
        ...(workflow?.department_id ? [{
          key: 'channel-trigger', label: triggerText.title,
          children: activeTab === 'channel-trigger' ? <ChannelTriggerPanel key={workflow.id} workflowId={workflow.id}
            onSaved={revision => props.onSuccess({ ...workflow, revision })} /> : null,
        }] : []),
        { key: 'canvas', label: 'Workflow diagram', children: <WorkflowDiagramPanel model={model} /> },
        { key: 'ai', label: 'Templates and connector scope', children: <WorkflowGeneratorPanel model={model} /> },
        { key: 'yaml', label: 'Advanced · YAML', children: <WorkflowYamlPanel model={model} /> },
      ]} />

      {/* Modal to Create New Skill with Git / Local repo location */}
      <Modal
        title={
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <FileTextOutlined style={{ color: '#f59e0b' }} />
            <span>Create New Skill for Workflow (Define New Skill with Repo Location)</span>
          </div>
        }
        open={createSkillModalOpen}
        onCancel={() => setCreateSkillModalOpen(false)}
        onOk={() => newSkillForm.submit()}
        confirmLoading={creatingSkill}
        okText="Add Skill to Workflow"
      >
        <Form
          form={newSkillForm}
          layout="vertical"
          onFinish={handleCreateNewSkill}
          initialValues={{ source: 'git', save_to_library: true }}
        >
          <Form.Item
            name="name"
            label={<span style={{ color: '#f0f6fc' }}>Skill Name</span>}
            rules={[{ required: true, message: 'Skill name is required' }]}
          >
            <Input placeholder="e.g., Daily Git Reporter" style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }} />
          </Form.Item>

          <Form.Item
            name="source"
            label={<span style={{ color: '#f0f6fc' }}>Skill Source Type</span>}
          >
            <Radio.Group>
              <Radio value="git" style={{ color: '#f0f6fc' }}><GithubOutlined /> Git Repository</Radio>
              <Radio value="local" style={{ color: '#f0f6fc' }}><FolderOpenOutlined /> Local Filesystem Path</Radio>
              <Radio value="custom" style={{ color: '#f0f6fc' }}>Inline Instructions</Radio>
            </Radio.Group>
          </Form.Item>

          <Form.Item
            name="location"
            label={<span style={{ color: '#f0f6fc' }}>Repository / Path Location (Repo or Local Path)</span>}
            tooltip="URL of Git repo (e.g. https://github.com/example-org/skills.git) or local path (e.g. /path/to/skills/my-skill)"
          >
            <Input
              placeholder="e.g. https://github.com/example-org/example-repo.git or /path/to/skill"
              style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
            />
          </Form.Item>

          <Form.Item
            name="description"
            label={<span style={{ color: '#f0f6fc' }}>Description</span>}
          >
            <Input placeholder="Brief explanation of what this skill does" style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }} />
          </Form.Item>

          <Form.Item
            name="content"
            label={<span style={{ color: '#f0f6fc' }}>Skill Instructions / Prompt Specification</span>}
          >
            <Input.TextArea
              rows={3}
              placeholder="# Instructions for agent when using this skill..."
              style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
            />
          </Form.Item>

          <Form.Item name="save_to_library" valuePropName="checked">
            <Checkbox style={{ color: '#8b949e' }}>Also save skill to platform library for other workflows</Checkbox>
          </Form.Item>
        </Form>
      </Modal>
    </>
  );

  return props.inline ? (
    <section aria-labelledby="workflow-editor-title" style={{ width: 'min(100%, 1000px)', marginInline: 'auto', paddingBlockEnd: 24 }}>
      <header style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap',
        gap: 12, marginBlockEnd: 20, padding: '16px 20px', borderRadius: 12, border: '1px solid #30363d',
        background: '#161b22', position: 'sticky', top: 0, zIndex: 5 }}>
        <h1 id="workflow-editor-title" style={{ margin: 0, fontSize: 24 }}>{title}</h1>
        {actions}
      </header>
      {editor}
    </section>
  ) : <Modal open title={title} onCancel={saving ? undefined : onClose} width={1000} footer={actions}>{editor}</Modal>;
};
