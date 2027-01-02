import { PrPermissionSummary } from './PrPermissionSummary';
import { useWorkflowChatText } from '../../i18n/workflowChat';
import { Form, Input, Button, Select, Checkbox, Tag, Row, Col, Card, Space, Collapse } from 'antd';
import { PlusOutlined, DeleteOutlined, FileTextOutlined, GithubOutlined, FolderOpenOutlined, GlobalOutlined, LinkOutlined } from '@ant-design/icons';


import { useWorkflowBuilder } from './useWorkflowBuilder';
import { WorkflowRepositoryFields } from './WorkflowRepositoryFields';
import { DagApprovalFields } from './DagApprovalFields';
import { SharedWorkspaceFields } from './SharedWorkspaceFields';
import { WorkflowStepAttemptFields } from './WorkflowStepAttemptFields';
import { WorkflowDomainField } from './WorkflowDomainField';

export function WorkflowStepsPanel({ model }: { model: ReturnType<typeof useWorkflowBuilder> }) {
  const {
    workflowName, setWorkflowName, description, setDescription, cronExpression,
    setCronExpression, webhookEnabled, setWebhookEnabled, channelProvider, setChannelProvider, channelId,
    setChannelId, triggerEnabled, setTriggerEnabled, notifyMode, setNotifyMode,
    agentOptions, getChannelLabel, telegramChannels, slackChannels, allowedMcps, workflowSkills, catalogSkills,
    setCreateSkillModalOpen, steps, syncToYaml, handleAddStep, handleUpdateStep,
    handleDeleteStep, handleAttachExistingSkill, handleRemoveSkill,
  } = model;
  const text = useWorkflowChatText();
  const workflowRestricted = Boolean(model.sharedWorkspace || allowedMcps.length
    || steps.some(step => step.params?.workspace?.connector_id));
  return (
<div>
                {/* Basic Meta */}
                <Row gutter={12} style={{ marginBottom: '12px' }}>
                  <Col span={24}>
                    <Form.Item label={<span style={{ color: '#f0f6fc' }}>Workflow Name</span>} style={{ marginBottom: '8px' }}>
                      <Input
                        aria-label="Workflow name" placeholder="e.g. Weekly team summary"
                        value={workflowName}
                        onChange={(e) => {
                          setWorkflowName(e.target.value);
                          syncToYaml(e.target.value);
                        }}
                        style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
                      />
                    </Form.Item>
                  </Col>

                </Row>

                <Form.Item label={<span style={{ color: '#f0f6fc' }}>Description</span>} style={{ marginBottom: '12px' }}>
                  <Input.TextArea
                    rows={2}
                    value={description}
                    onChange={(e) => {
                      setDescription(e.target.value);
                      syncToYaml(workflowName, e.target.value);
                    }}
                    style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
                  />
                </Form.Item>

                <Collapse ghost style={{ marginBottom: 16 }} items={[
                  { key: 'timing', label: 'When to run and notify', children: <>
                    <div>
                    <Form.Item label={<span style={{ color: '#f0f6fc' }}>Cron Schedule (Optional)</span>} style={{ marginBottom: '8px' }}>
                      <Input
                        placeholder="e.g. 0 9 * * * (Every day 9 AM)"
                        value={cronExpression}
                        onChange={(e) => {
                          setCronExpression(e.target.value);
                          syncToYaml(workflowName, description, steps, e.target.value);
                        }}
                        style={{ background: '#161b22', borderColor: '#30363d', color: '#f0f6fc' }}
                      />
                    </Form.Item>
                  </div>
                    <Checkbox checked={webhookEnabled} onChange={event => {
                      setWebhookEnabled(event.target.checked);
                      void syncToYaml(workflowName, description, steps, cronExpression, event.target.checked);
                    }}>Enable webhook</Checkbox>
                {/* Channel Binding Section */}
                <Card
                  size="small"
                  style={{ background: '#161b22', borderColor: '#30363d', marginBottom: '16px' }}
                  title={
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <LinkOutlined style={{ color: '#10b981' }} />
                      <span style={{ color: '#f0f6fc', fontWeight: 700, fontSize: '13px' }}>
                        Channel Binding (Link Workflow to Configured Channel)
                      </span>
                    </div>
                  }
                >
                  <Row gutter={16} align="middle">
                    <Col span={6}>
                      <span style={{ fontSize: '12px', color: '#8b949e', display: 'block', marginBottom: '4px' }}>
                        Channel Provider:
                      </span>
                      <Select
                        size="small"
                        value={channelProvider}
                        onChange={(val) => {
                          const newProv = val;
                          let newChan = '';
                          if (newProv === 'telegram') {
                            newChan = telegramChannels[0] || '';
                          } else if (newProv === 'slack') {
                            newChan = slackChannels[0] || '';
                          }
                          setChannelProvider(newProv);
                          setChannelId(newChan);
                          syncToYaml(
                            workflowName,
                            description,
                            steps,
                            cronExpression,
                            webhookEnabled,
                            newProv,
                            newChan,
                            triggerEnabled,
                            notifyMode,
                            allowedMcps,
                            workflowSkills
                          );
                        }}
                        style={{ width: '100%' }}
                        options={[
                          { label: 'Telegram', value: 'telegram' },
                          { label: 'Slack', value: 'slack' },
                          { label: 'None', value: '' },
                        ]}
                      />
                    </Col>
                    <Col span={7}>
                      <span style={{ fontSize: '12px', color: '#8b949e', display: 'block', marginBottom: '4px' }}>
                        Target Channel:
                      </span>
                      <Select
                        size="small"
                        showSearch
                        allowClear
                        value={channelId || undefined}
                        disabled={!channelProvider}
                        placeholder={channelProvider ? 'Select configured channel' : 'Select provider first'}
                        onChange={(val) => {
                          const newChan = val || '';
                          setChannelId(newChan);
                          syncToYaml(
                            workflowName,
                            description,
                            steps,
                            cronExpression,
                            webhookEnabled,
                            channelProvider,
                            newChan,
                            triggerEnabled,
                            notifyMode,
                            allowedMcps,
                            workflowSkills
                          );
                        }}
                        style={{ width: '100%' }}
                        options={(channelProvider === 'telegram'
                          ? telegramChannels
                          : channelProvider === 'slack'
                          ? slackChannels
                          : []
                        ).map((ch) => ({ label: getChannelLabel(channelProvider, ch), value: ch }))}
                      />
                    </Col>
                    <Col span={6}>
                      <span style={{ fontSize: '12px', color: '#8b949e', display: 'block', marginBottom: '4px' }}>
                        Notification Mode:
                      </span>
                      <Select
                        size="small"
                        value={['ON_COMPLETE', 'ON_FAILURE', 'ALWAYS'].includes(notifyMode) ? 'COMPLETION_ONLY' : notifyMode}
                        onChange={(val) => {
                          setNotifyMode(val);
                          syncToYaml(
                            workflowName,
                            description,
                            steps,
                            cronExpression,
                            webhookEnabled,
                            channelProvider,
                            channelId,
                            triggerEnabled,
                            val,
                            allowedMcps,
                            workflowSkills
                          );
                        }}
                        style={{ width: '100%' }}
                        options={[
                          { label: text.notifyEachStep, value: 'EACH_STEP' },
                          { label: text.notifyStartComplete, value: 'START_AND_COMPLETE' },
                          { label: text.notifyCompletion, value: 'COMPLETION_ONLY' },
                          { label: text.notifyNone, value: 'NONE' },
                        ]}
                      />
                    </Col>
                    <Col span={5}>
                      <div style={{ paddingTop: '18px' }}>
                        <Checkbox
                          checked={triggerEnabled}
                          onChange={(e) => {
                            const val = e.target.checked;
                            setTriggerEnabled(val);
                            syncToYaml(
                              workflowName,
                              description,
                              steps,
                              cronExpression,
                              webhookEnabled,
                              channelProvider,
                              channelId,
                              val,
                              notifyMode,
                              allowedMcps,
                              workflowSkills
                            );
                          }}
                          style={{ color: '#f0f6fc', fontSize: '12px' }}
                        >
                          Trigger Enabled
                        </Checkbox>
                      </div>
                    </Col>
                  </Row>
                </Card>

                  </> },
                  { key: 'resources', label: text.workflowSkillsWorkspace, children: <>
                <SharedWorkspaceFields model={model} />
                {/* Skills Management Section */}
                <Card
                  size="small"
                  style={{ background: '#161b22', borderColor: '#30363d', marginBottom: '16px' }}
                  title={
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <FileTextOutlined style={{ color: '#f59e0b' }} />
                        <span style={{ color: '#f0f6fc', fontWeight: 700, fontSize: '13px' }}>
                          {text.workflowSkills} ({workflowSkills.length})
                        </span>
                      </div>
                      <Space>
                        <Select
                          size="small"
                          placeholder="+ Attach Platform Skill"
                          style={{ width: 180 }}
                          onChange={handleAttachExistingSkill}
                          value={undefined}
                          options={catalogSkills.map((s) => ({
                            label: `${s.name} (${s.source || 'builtin'})`,
                            value: s.id,
                          }))}
                        />
                        <Button
                          size="small"
                          type="primary"
                          icon={<PlusOutlined />}
                          onClick={() => setCreateSkillModalOpen(true)}
                          style={{ background: '#f59e0b', borderColor: '#d97706', color: '#000', fontWeight: 700 }}
                        >
                          + Create New Skill
                        </Button>
                      </Space>
                    </div>
                  }
                >
                  <div style={{ color: '#8b949e', marginBottom: 12 }}>{text.skillInheritance}</div>
                  {workflowSkills.length === 0 ? (
                    <div style={{ color: '#8b949e', fontSize: '12px', textAlign: 'center', padding: '12px 0' }}>
                      No skills attached yet. Attach an existing skill or create a new one with a Git/Local repo location.
                    </div>
                  ) : (
                    <Row gutter={[8, 8]}>
                      {workflowSkills.map((sk) => (
                        <Col span={12} key={sk.id}>
                          <div
                            style={{
                              background: '#0d1117',
                              border: '1px solid #30363d',
                              borderRadius: '8px',
                              padding: '8px 12px',
                              display: 'flex',
                              justifyContent: 'space-between',
                              alignItems: 'center',
                            }}
                          >
                            <div>
                              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                                <span style={{ fontWeight: 700, color: '#f0f6fc', fontSize: '12px' }}>{sk.name}</span>
                                <Tag
                                  color={sk.source === 'git' ? 'purple' : sk.source === 'local' ? 'blue' : 'gold'}
                                  style={{ fontSize: '10px', margin: 0 }}
                                >
                                  {sk.source === 'git' ? <GithubOutlined /> : sk.source === 'local' ? <FolderOpenOutlined /> : <GlobalOutlined />}{' '}
                                  {sk.source.toUpperCase()}
                                </Tag>
                              </div>
                              {sk.location && (
                                <div style={{ fontSize: '10px', color: '#8b949e', fontFamily: 'monospace', marginTop: '2px' }}>
                                  Location: {sk.location}
                                </div>
                              )}
                            </div>
                            <Button
                              size="small"
                              type="text"
                              danger
                              icon={<DeleteOutlined />}
                              onClick={() => handleRemoveSkill(sk.id)}
                            />
                          </div>
                        </Col>
                      ))}
                    </Row>
                  )}
                </Card>

                  </> },
                ]} />

                <h2 style={{ fontSize: 18, marginBlock: '16px 10px' }}>Steps</h2>
                {!steps.length && <p style={{ color: '#8b949e' }}>Add a step to give an agent its first task.</p>}

                <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', marginBottom: '16px' }}>
                  {steps.map((st, idx) => (
                    <Card
                      key={st.key || idx}
                      size="small"
                      style={{ background: '#161b22', borderColor: '#30363d' }}
                      title={
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                          <Tag color="cyan">#{idx + 1}</Tag>
                          <span style={{ color: '#f0f6fc', fontWeight: 600 }}>{st.name || st.key}</span>
                        </div>
                      }
                      extra={
                        <Button
                          size="small"
                          danger
                          aria-label={`Delete ${st.name || st.key}`}
                          icon={<DeleteOutlined />}
                          onClick={() => handleDeleteStep(idx)}
                        />
                      }
                    >
                      <Row gutter={8} style={{ marginBottom: '8px' }}>

                        <Col xs={24} sm={12}>
                          <span style={{ fontSize: '11px', color: '#8b949e' }}>Step Name:</span>
                          <Input
                            size="small"
                            aria-label="Step name"
                            value={st.name}
                            onChange={(e) => handleUpdateStep(idx, { name: e.target.value })}
                            style={{ background: '#0d1117', borderColor: '#30363d', color: '#f0f6fc' }}
                          />
                        </Col>
                        <Col xs={24} sm={12}>
                          <span style={{ fontSize: '11px', color: '#8b949e' }}>Assigned Agent:</span>
                          <Select
                            size="small"
                            style={{ width: '100%' }}
                            aria-label="Assigned agent"
                            value={st.agent_id}
                            onChange={(val) => {
                              const params = { ...st.params };
                              delete params.agent_domain_id;
                              handleUpdateStep(idx, { agent_id: val, params });
                            }}
                            options={agentOptions.map(option => option.value === '__workflow_runner__' ? { ...option, label: text.plannedRunner } : option)}
                          />
                        </Col>
                      </Row>

                      <div style={{ marginBottom: '8px' }}>
                        <span style={{ fontSize: '11px', color: '#8b949e' }}>What should the agent do?</span>
                        <Input.TextArea
                          rows={2}
                          aria-label="Step task"
                          size="small"
                          value={st.prompt_template}
                          onChange={(e) => handleUpdateStep(idx, { prompt_template: e.target.value })}
                          style={{ background: '#0d1117', borderColor: '#30363d', color: '#f0f6fc' }}
                        />
                      </div>

                      <Row gutter={8}>
                        <Col span={24}>
                          <span style={{ fontSize: '11px', color: '#8b949e' }}>Runs after</span>
                          <Select
                            mode="multiple"
                            size="small"
                            style={{ width: '100%' }}
                            aria-label="Runs after"
                            value={st.depends_on}
                            onChange={(val) => handleUpdateStep(idx, { depends_on: val })}
                            options={steps.filter((_, i) => i !== idx).map((s) => ({ label: s.name || s.key, value: s.key }))}
                            placeholder="No prerequisite steps"
                          />
                        </Col>

                      </Row>
                      <Collapse ghost items={[{ key: 'advanced', label: 'Step settings', children: <>
                        <Row gutter={8}>
                          <Col span={8}>
                          <span style={{ fontSize: '11px', color: '#8b949e' }}>Step Key:</span>
                          <Input
                            size="small"
                            value={st.key}
                            onChange={(e) => handleUpdateStep(idx, { key: e.target.value })}
                            style={{ background: '#0d1117', borderColor: '#30363d', color: '#f0f6fc' }}
                          />
                        </Col>
                          <Col span={8}>
                          <span style={{ fontSize: '11px', color: '#8b949e' }}>Timeout (Seconds):</span>
                          <Input
                            size="small"
                            type="number"
                            value={st.timeout_seconds || 300}
                            onChange={(e) => handleUpdateStep(idx, { timeout_seconds: parseInt(e.target.value) || 300 })}
                            style={{ background: '#0d1117', borderColor: '#30363d', color: '#f0f6fc' }}
                          />
                        </Col>
                        </Row>
                      {model.effectiveDepartmentId && st.agent_id !== '__workflow_runner__' &&
                        ((!st.type && !st.params?.dag_approval && !st.params?.shared_workspace) || st.params?.agent_domain_id) &&
                        <WorkflowDomainField key={JSON.stringify([model.effectiveDepartmentId, st.agent_id, st.key])}
                          department={model.effectiveDepartmentId} agent={st.agent_id} value={st.params?.agent_domain_id}
                          onChange={id => {
                            const params = { ...st.params };
                            if (id) params.agent_domain_id = id;
                            else delete params.agent_domain_id;
                            handleUpdateStep(idx, { params });
                          }} />}
                      <WorkflowStepAttemptFields step={st} workflowRestricted={workflowRestricted} sharedWorkflow={Boolean(model.sharedWorkspace)}
                        workflowBackend={model.executionBackend} onChange={changes => handleUpdateStep(idx, changes)} />
                      <PrPermissionSummary step={st} />
                      {/* MCP and Skill assignment per step */}
                      {!st.params?.shared_workspace && <DagApprovalFields department={model.effectiveDepartmentId} step={st} onChange={changes => handleUpdateStep(idx, changes)} />}
                      {!st.params?.dag_approval && !st.params?.shared_workspace && <WorkflowRepositoryFields step={st} catalog={model.workspaceCatalog}
                        departmentId={model.effectiveDepartmentId}
                        error={model.workspaceCatalogError} loading={model.resourcesLoading}
                        onChange={changes => handleUpdateStep(idx, changes)} />}
                      <Row gutter={8} style={{ marginBottom: '8px' }}>
                        <Col span={12}>
                          <span style={{ fontSize: '11px', color: '#8b949e' }}>Step MCP Connectors:</span>
                          <Select
                            mode="multiple"
                            disabled={Boolean(st.params?.workspace || st.params?.dag_approval || st.params?.shared_workspace)}
                            size="small"
                            style={{ width: '100%' }}
                            value={st.mcp_servers || []}
                            onChange={(val) => handleUpdateStep(idx, { mcp_servers: val })}
                            options={allowedMcps.map((m) => ({ label: m.toUpperCase(), value: m }))}
                            placeholder="Select step MCPs..."
                          />
                        </Col>

                      </Row>

                      </> }]} />
                    </Card>
                  ))}
                </div>
                <Button block type="dashed" icon={<PlusOutlined />} onClick={handleAddStep}
                  style={{ marginBottom: 16 }}>Add step</Button>
              </div>
  );
}
