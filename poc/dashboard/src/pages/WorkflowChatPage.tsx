import { useEffect, useRef } from 'react';
import { Alert, Button, Card, Collapse, Input, Select, Space, Spin, Steps, Tag, Typography } from 'antd';
import type { ComponentRef } from 'react';
import { SendOutlined, BulbOutlined, ApartmentOutlined, FileTextOutlined, PullRequestOutlined, CommentOutlined } from '@ant-design/icons';
import { Link } from 'react-router-dom';
import { useTranslation } from '../i18n';
import { useWorkflowChat } from '../components/workflows/useWorkflowChat';
import './workflowChatPage.css';

export default function WorkflowChatPage() {
  const model = useWorkflowChat();
  const { text, context, department, messages, input, job, workflow, error, working, loading, active } = model;
  const { dir } = useTranslation();
  const composer = useRef<ComponentRef<typeof Input.TextArea>>(null);
  const transcript = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const panel = transcript.current;
    if (panel) panel.scrollTop = panel.scrollHeight;
  }, [messages, active]);
  const clarifications = job?.result?.clarifications || [];
  const blockedResources = new Set(clarifications.map(item => `${item.step_key}:${item.resource_index}`));
  const stepNames = new Map(workflow?.steps.map(step => [step.key, step.name]));
  const trigger = workflow?.channel_trigger;
  const triggerBinding = context?.catalog?.channel_trigger_bindings?.find(binding => binding.id === trigger?.binding_id);
  const showPreview = messages.length > 0 || !!workflow;
  const created = job?.status === 'CREATED';
  const allowed = !!context?.selection && !!department;
  const examples = [
    { prompt: text.example1, icon: <FileTextOutlined /> },
    { prompt: text.example2, icon: <PullRequestOutlined /> },
  ];
  const connectors = context?.catalog?.connectors || [];
  const agentLabel = (id: string) => {
    const agent = context?.catalog?.agents.find(item => item.id === id);
    return agent?.provision_on_create ? text.plannedRunner : agent?.name || id;
  };
  const skillLabel = (id: string) => context?.catalog?.skills?.find(skill => skill.id === id)?.name || id;
  const channelLabel = (connectorId: string, id: string) => connectors.find(c => c.id === connectorId)?.channel_labels?.[id] || id;
  return <section className="workflow-chat-page" dir={dir} aria-labelledby="workflow-chat-heading">
    <header className="workflow-chat-header">
      <Link className="workflow-chat-back" to="/workflows"><ApartmentOutlined /> {text.backToWorkflows}</Link>
      <Typography.Title id="workflow-chat-heading" level={1} className="workflow-chat-title">
        <span className="workflow-chat-icon" aria-hidden="true"><BulbOutlined /></span>
        {text.title}
      </Typography.Title>
      <Typography.Paragraph type="secondary">{text.intro}</Typography.Paragraph>
    </header>
    <Space wrap className="workflow-chat-settings">
      <Select aria-label={text.department} placeholder={text.department} value={department || undefined}
        style={{ minWidth: 200 }} disabled={working || messages.length > 0}
        options={context?.departments.map(d => ({ label: d.name, value: d.id }))} onChange={model.setDepartment} />
      <Typography.Text type="secondary">{text.using}: <strong>{job?.model || context?.selection?.model_id || '—'}</strong></Typography.Text>
      {messages.length > 0 && <Button type="text" disabled={working} onClick={model.reset}>{text.newChat}</Button>}
    </Space>
    {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} action={<Button size="small" onClick={model.refresh}>{text.retry}</Button>} />}
    {job?.diagnostics && <details>
      <summary>{text.diagnostics}</summary>
      <pre dir="ltr" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
        {JSON.stringify({ job_id: job.id, provider: job.provider, model: job.model, ...job.diagnostics }, null, 2)}
      </pre>
    </details>}
    {loading && <Spin />}
    {!loading && context && !context.departments.length && <Alert type="info" message={text.noDepartments} />}
    {!loading && context && !context.selection && <Alert type="warning" message={text.noModel} />}
    {context?.catalog && !context.catalog.agents.length && <Alert type="info" message={text.noAgents} style={{ marginBottom: 12 }} />}
    <div className={showPreview ? "workflow-chat-grid workflow-chat-grid--with-preview" : "workflow-chat-grid"}>
      <Card title={text.conversation} className="workflow-chat-card">
        <div className="workflow-chat-transcript" ref={transcript} role="log" aria-label={text.conversation}>
          {!messages.length && <div className="workflow-chat-empty">
            <span className="workflow-chat-empty-icon" aria-hidden="true"><CommentOutlined /></span>
            <Typography.Title level={4}>{text.empty}</Typography.Title>
            <Typography.Paragraph type="secondary">{text.starterHint}</Typography.Paragraph>
            <div className="workflow-chat-examples">
              {examples.map(({ prompt, icon }) => (
                <Button key={prompt} icon={icon} disabled={working || loading || !allowed}
                  onClick={() => { model.setInput(prompt); composer.current?.focus(); }}>
                  {prompt}
                </Button>
              ))}
            </div>
          </div>}
          {messages.map((message, index) => <div key={index} style={{ marginBottom: 18, padding: 12, borderRadius: 12,
            background: message.role === 'user' ? 'rgba(99,102,241,.15)' : 'rgba(128,128,128,.06)' }}>
            <Typography.Text strong>{message.role === 'user' ? text.you : text.assistant}</Typography.Text>
            <div style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', marginTop: 6 }}>{message.content}</div>
          </div>)}
          {active && <Space><Spin size="small" /><Typography.Text type="secondary">{text.thinking}</Typography.Text></Space>}
        </div>
        <Input.TextArea ref={composer} aria-label={text.placeholder} value={input} onChange={e => model.setInput(e.target.value)}
          placeholder={text.placeholder} maxLength={8000} autoSize={{ minRows: 3, maxRows: 6 }}
          disabled={working || !allowed || loading || created}
          onPressEnter={e => { if ((e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) { e.preventDefault(); void model.send(); } }} />
        <Space className="workflow-chat-actions">
          {active ? <Button disabled={model.submitting} onClick={() => void model.stop()}>{text.stop}</Button> :
            <Button type="primary" icon={<SendOutlined />} loading={working} disabled={!input.trim() || !allowed || loading || created}
              onClick={() => void model.send()}>{text.send}</Button>}
        </Space>
      </Card>
      {showPreview && <Card title={text.preview} className="workflow-chat-card">
        {!workflow ? <div className="workflow-chat-preview-empty">
          <span className="workflow-chat-empty-icon" aria-hidden="true"><ApartmentOutlined /></span>
          <Typography.Paragraph type="secondary">{text.previewEmpty}</Typography.Paragraph>
        </div> : <>
          <Typography.Title level={4} style={{ marginTop: 0 }}>{workflow.name}</Typography.Title>
          <Typography.Paragraph type="secondary">{workflow.description}</Typography.Paragraph>
          <Tag>{workflow.cron_expression ? `${text.schedule}: ${workflow.cron_expression}` : text.manual}</Tag>
          {trigger && <Typography.Paragraph>
            <Tag color={triggerBinding ? 'blue' : 'warning'}>{text.channelTrigger}</Tag>
            <bdi dir="ltr">{triggerBinding ? channelLabel(triggerBinding.connector_id, triggerBinding.channel_id) : text.unavailable}</bdi>
            {' · '}<bdi dir="auto">{trigger.pattern}</bdi>
            {' · '}{trigger.enabled ? text.triggerAfterActivation : text.triggerDisabled}
            {trigger.relevance && <><br /><Typography.Text strong>{text.triggerRelevance}</Typography.Text>{' '}
              <bdi dir="auto">{trigger.relevance.instructions}</bdi></>}
          </Typography.Paragraph>}
          <Steps direction="vertical" size="small" style={{ marginTop: 20, marginBottom: 16 }}
            items={workflow.steps.map(step => ({ status: 'wait' as const, title: step.name, description: <>
              <Typography.Text type="secondary">{agentLabel(step.agent_id)}</Typography.Text>
              <div>
                <Typography.Text type="secondary">{step.depends_on.length ? text.dependencies : text.noDependencies}</Typography.Text>{' '}
                <Space size={[4, 4]} wrap>
                  {step.depends_on.map(key => <Tag key={key}><bdi>{stepNames.get(key) || key}</bdi></Tag>)}
                </Space>
              </div>
              {step.approval_checkpoint && <Tag color="orange" title={text.checkpointScope}>{step.approval_checkpoint.channel_binding_id ? text.channelCheckpoint : text.dashboardCheckpoint} · {step.approval_checkpoint.mode === 'CONTINUATION' ? text.continuationApproval : text.independentApproval}</Tag>}
              {step.pr_write_approval && <details style={{ marginBlock: 4 }}>
                <summary>{text.exactPrWrite}</summary>
                <Typography.Text><bdi dir="ltr">
                  {step.pr_write_approval.intent.arguments.repository} #{step.pr_write_approval.intent.arguments.pull_number}
                  {' · '}{step.pr_write_approval.intent.arguments.head_sha}
                </bdi></Typography.Text>
                <div><bdi dir="ltr">{step.pr_write_approval.intent.operation}
                  {step.pr_write_approval.intent.arguments.event && ` · ${step.pr_write_approval.intent.arguments.event}`}
                </bdi></div>
                <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                  {step.pr_write_approval.intent.arguments.body}
                </Typography.Paragraph>
              </details>}
              {step.human_approval && <Tag color="orange">{text.humanApproval}{step.human_approval.merge_after_approval ? ` · ${text.mergeAfterApproval}` : ''}</Tag>}
              {step.workspace && <div><Tag color={step.workspace.mode === 'write' ? 'orange' : 'blue'}>{text.workspace}: {step.workspace.repository} · {step.workspace.mode === 'write' ? text.draftPr : text.readWorkspace}</Tag></div>}
              {step.resources.length > 0 && <Space size={[4, 4]} wrap>
                {step.resources.map((resource, index) => {
                  const blocked = blockedResources.has(`${step.key}:${index}`);
                  const label = [resource.repository, resource.channel_id ? channelLabel(resource.connector_id, resource.channel_id) : null,
                    resource.tool_name].filter(Boolean).join(' · ');
                  return <Tag key={index} color={blocked ? 'warning' : job?.result?.ready ? 'success' : undefined}
                    style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>
                    <bdi dir="ltr">{label}</bdi>
                    {blocked ? ` · ${text.capabilityBlocked}` : job?.result?.ready ? ` · ${text.capabilityAuthorized}` : ''}
                  </Tag>;
                })}
              </Space>}
            </> }))} />
          <Typography.Paragraph>{text.workflowSkills}: </Typography.Paragraph>
          {[...new Set([...(workflow.skills || []), ...workflow.steps.flatMap(step => step.skills || [])])].map(id =>
            <Tag color="purple" key={id} title={id}>{skillLabel(id)}</Tag>)}
          <Typography.Paragraph type="secondary">{text.skillInheritance}</Typography.Paragraph>
          {workflow.steps.some(step => step.workspace) && context?.catalog?.workspace_readiness &&
            !context.catalog.workspace_readiness.configured && <Alert type="warning" message={text.workspaceSetupRequired}
              description={context.catalog.workspace_readiness.errors.join(' ')} style={{ marginBottom: 12 }} />}
          {workflow.destination && <Typography.Paragraph>{text.delivery}: <Typography.Text code>{channelLabel(workflow.destination.connector_id, workflow.destination.channel_id)}</Typography.Text>{' · '}
            {workflow.destination.notify_mode === 'EACH_STEP' ? text.notifyEachStep : workflow.destination.notify_mode === 'START_AND_COMPLETE' ? text.notifyStartComplete : workflow.destination.notify_mode === 'NONE' ? text.notifyNone : text.notifyCompletion}</Typography.Paragraph>}
          {clarifications.length > 0 && <Alert type="info" message={text.capabilityHelp}
            description={<Space wrap>
              <Typography.Link href="/organization" target="_blank" rel="noopener noreferrer">{text.organizationSetup}</Typography.Link>
              <Typography.Link href="/mcp" target="_blank" rel="noopener noreferrer">{text.connectorSetup}</Typography.Link>
            </Space>} style={{ marginBottom: 12 }} />}
          {!!job?.result?.errors.length && <Alert type="warning" message={text.invalid}
            description={<details><summary>{text.validationDetails}</summary>
              <pre dir="ltr" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                {job.result.errors.join('\n')}
              </pre>
            </details>} style={{ marginBottom: 12 }} />}
          {created ? <Alert type="success" showIcon message={text.created}
            description={<Link to="/workflows">{text.backToWorkflows}</Link>} /> : <>
            <Button type="primary" block disabled={!job?.result?.ready || working || loading} onClick={() => void model.create()}>{text.create}</Button>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>{text.inactive}</Typography.Paragraph>
          </>}
        </>}
      </Card>}
    </div>
    <Collapse ghost style={{ marginTop: 12 }} items={[{ key: 'resources', label: text.resources, children: <>
      <Typography.Paragraph type="secondary">{text.missing}</Typography.Paragraph>
      {!!context?.catalog?.skills?.length && <div style={{ marginBottom: 12 }}>
        <Typography.Text strong>{text.skills}: </Typography.Text>
        {context.catalog.skills.map(skill => <Tag key={skill.id} title={skill.description}>{skill.plugin} / {skill.name}</Tag>)}
      </div>}
      {connectors.map(connector => <div key={connector.id} style={{ marginBottom: 12 }}>
        <Typography.Text strong>{connector.name}</Typography.Text>{' '}
        <Tag color={connector.execution_supported || connector.workspace_operations?.length ? 'success' : 'default'}>{connector.execution_supported || connector.workspace_operations?.length ? text.available : text.unavailable}</Tag>
        {[{ label: text.repositories, items: connector.repositories }, { label: text.channels, items: connector.channels.map(id => connector.channel_labels?.[id] || id) }, { label: text.tools, items: connector.tools }, { label: text.workspace, items: connector.workspace_operations || [] }].map(({ label, items }) =>
          items.length > 0 ? <div key={String(label)}><Typography.Text type="secondary">{String(label)}: </Typography.Text>
            {items.map(value => <Tag key={value}>{value}</Tag>)}</div> : null)}
      </div>)}
    </> }]} />
  </section>;
}
