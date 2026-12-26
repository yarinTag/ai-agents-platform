import { useWorkflowHubText } from '../i18n/workflowHub';
import { useTranslation } from '../i18n';
import { usePermissions } from '../hooks/usePermissions';
import { useAuth } from '../context/AuthContext';
import React, { useEffect, useState } from 'react';
import { useWorkflowChatText } from '../i18n/workflowChat';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { Table, Button, Modal, Space, Card, Row, Col, Statistic, Tabs, Input, message, Switch, Form, Alert, Select, Collapse } from 'antd';
import { ApartmentOutlined, PlayCircleOutlined, PlusOutlined, ReloadOutlined, CodeOutlined, ThunderboltOutlined, CheckCircleOutlined, SyncOutlined, SafetyCertificateOutlined, CopyOutlined } from '@ant-design/icons';
import { WorkflowHistoryDrawer } from '../components/workflows/WorkflowHistoryDrawer';
import { WorkflowSettingsDrawer } from '../components/workflows/WorkflowSettingsDrawer';
import { CreateWorkflowModal } from '../components/workflows/CreateWorkflowModal';
import { WorkflowCanvasGraph } from '../components/workflows/WorkflowCanvasGraph';
import { WorkflowImpact } from '../components/workflows/WorkflowImpact';
import { WorkflowEvaluations } from '../components/workflows/WorkflowEvaluations';
import { ResourceLocksPanel } from '../components/workflows/ResourceLocksPanel';
import { useWorkflowImpactText } from '../i18n/workflowImpact';
import { useWorkflowEvaluationText } from '../i18n/workflowEvaluation';
import { useResourceLocksText } from '../i18n/resourceLocks';
import { DagApprovalsInbox } from '../components/workflows/DagApprovalsInbox';
import { useDagApprovalsText } from '../i18n/dagApprovals';
const { TextArea } = Input;

import { useWorkflowsPage } from './useWorkflowsPage';
import { createWorkflowColumns } from './workflowColumns';
import { createWorkflowExecutionColumns } from './workflowExecutionColumns';
import { WorkflowExecutionDrawer } from './WorkflowExecutionDrawer';

function formatWorkflowDefinition(value: string): string {
  try {
    return JSON.stringify(JSON.parse(value), null, 2);
  } catch {
    return value;
  }
}

export const WorkflowsPage: React.FC = () => {
  const { user, departments, organization, activeDepartmentId } = useAuth();
  const { canRead, canManage, canOperate } = usePermissions();
  const [search, setSearch] = useSearchParams();
  const requestedTab = search.get('tab');
  const activeTab = requestedTab === 'executions' || (canRead && (requestedTab === 'impact' || requestedTab === 'evaluations' || requestedTab === 'locks'))
    ? requestedTab : 'workflows';
  const selectTab = (tab: string) => setSearch(previous => {
    const next = new URLSearchParams(previous);
    if (tab === 'workflows') next.delete('tab');
    else next.set('tab', tab);
    return next;
  });
  const metricsScope = JSON.stringify([organization?.id, user?.id, activeDepartmentId]);
  const model = useWorkflowsPage(selectTab);
  const text = useWorkflowHubText();
  const impactText = useWorkflowImpactText();
  const evaluationText = useWorkflowEvaluationText();
  const locksText = useResourceLocksText();
  const { locale, dir } = useTranslation();
  const navigate = useNavigate();
  const [approvalsOpen, setApprovalsOpen] = useState(false);
  const approvalText = useDagApprovalsText();
  const chatText = useWorkflowChatText();
  const {
    workflows,
    executions,
    loading,
    editingWorkflow,
    setEditingWorkflow,
    historyWorkflow,
    setHistoryWorkflow,
    settingsWorkflow,
    setSettingsWorkflow,
    createModalOpen,
    setCreateModalOpen,
    canvasModalOpen,
    setCanvasModalOpen,
    selectedWorkflow,
    selectedExecution,
    playgroundMode,
    runModalOpen,
    setRunModalOpen,
    runningWorkflow,
    runForm,
    executing,
    viewDefModalOpen,
    setViewDefModalOpen,
    loadData,
    handleExecute,
    runText,
    copyToClipboard,
    getParsedWorkflowSteps,
    handleDeleteStepFromCanvas,
    totalWorkflows,
    activeWorkflows,
    queuedRuns,
    deduplicatedRuns,
  } = model;
  useEffect(() => {
    const editId = search.get('edit');
    if (search.has('workflowChat') || !editId || loading || !canManage) return;
    const workflow = workflows.find(item => item.id === editId);
    if (!workflow) return;
    setEditingWorkflow(workflow);
    setCreateModalOpen(true);
    setSearch(previous => {
      const next = new URLSearchParams(previous);
      next.delete('edit');
      return next;
    }, { replace: true });
  }, [search, loading, canManage, workflows, setEditingWorkflow, setCreateModalOpen, setSearch]);

  if (search.has('workflowChat')) {
    return <Navigate to={{ pathname: '/workflows/create-with-ai', search: search.toString() }} replace />;
  }

  if (createModalOpen && canRead && (!editingWorkflow || canManage)) {
    return <CreateWorkflowModal
      key={editingWorkflow?.id || 'new'}
      inline
      open
      workflow={editingWorkflow}
      onClose={() => { setCreateModalOpen(false); setEditingWorkflow(null); }}
      onSuccess={() => {
        setCreateModalOpen(false);
        setEditingWorkflow(null);
        void loadData();
      }}
    />;
  }

  const workflowColumns = createWorkflowColumns(model, {
    canManage, canOperate, isOrgAdmin: user?.role === 'ORG_ADMIN',
  }, departments, text);
  const executionColumns = createWorkflowExecutionColumns(model, text, locale, (workflowId, executionId) => {
    navigate(`/workflows/${encodeURIComponent(workflowId)}/logs?${new URLSearchParams({ execution: executionId })}`);
  });
  return (
    <div dir={dir} style={{ padding: '24px', minHeight: '100vh', background: '#0a0d12' }}>
      {/* Header */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap', gap: 12,
          marginBottom: '20px',
        }}
      >
        <div>
          <h2
            style={{
              color: '#f0f6fc',
              margin: 0,
              fontSize: '22px',
              fontWeight: 700,
              letterSpacing: '0.5px',
              display: 'flex',
              alignItems: 'center',
              gap: '10px',
            }}
          >
            <ApartmentOutlined style={{ color: '#8b5cf6' }} />
            {text.title}
          </h2>
          <div style={{ color: '#8b949e', fontSize: '13px', marginTop: '4px' }}>
            {text.subtitle}
          </div>
        </div>

        <Space size={10} wrap>
          <Button disabled={!canRead} onClick={() => setApprovalsOpen(true)}>{approvalText.title}</Button>
          <Button disabled={!canRead} onClick={() => navigate('/workflows/create-with-ai')}>{chatText.entry}</Button>
          <Button
            icon={<ReloadOutlined spin={loading} />}
            onClick={() => loadData()}
            style={{
              background: '#161b22',
              borderColor: '#30363d',
              color: '#c9d1d9',
            }}
          >
            {text.refresh}
          </Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!canRead} onClick={() => { setEditingWorkflow(null); setCreateModalOpen(true); }}
            style={{
              background: '#8b5cf6',
              borderColor: '#8b5cf6',
              fontWeight: 600,
            }}
          >
            {text.create}
          </Button>
        </Space>
      </div>

      {/* Metrics Banner */}
      <Row gutter={[16, 16]} style={{ marginBottom: '24px' }}>
        <Col xs={24} sm={12} md={6}>
          <Card
            variant="borderless"
            style={{
              background: '#161b22',
              borderRadius: '8px',
              border: '1px solid #30363d',
            }}
          >
            <Statistic
              title={<span style={{ color: '#8b949e', fontSize: 12 }}>{text.total}</span>}
              value={totalWorkflows}
              prefix={<ApartmentOutlined style={{ color: '#8b5cf6', marginRight: 6 }} />}
              styles={{ content: { color: '#f0f6fc', fontWeight: 700 } }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card
            variant="borderless"
            style={{
              background: '#161b22',
              borderRadius: '8px',
              border: '1px solid #30363d',
            }}
          >
            <Statistic
              title={<span style={{ color: '#8b949e', fontSize: 12 }}>{text.activePipelines}</span>}
              value={activeWorkflows}
              prefix={<CheckCircleOutlined style={{ color: '#52c41a', marginRight: 6 }} />}
              styles={{ content: { color: '#f0f6fc', fontWeight: 700 } }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card
            variant="borderless"
            style={{
              background: '#161b22',
              borderRadius: '8px',
              border: '1px solid #30363d',
            }}
          >
            <Statistic
              title={<span style={{ color: '#8b949e', fontSize: 12 }}>{text.queued}</span>}
              value={queuedRuns}
              prefix={<ThunderboltOutlined style={{ color: '#fa8c16', marginRight: 6 }} />}
              styles={{ content: { color: '#fa8c16', fontWeight: 700 } }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card
            variant="borderless"
            style={{
              background: '#161b22',
              borderRadius: '8px',
              border: '1px solid #30363d',
            }}
          >
            <Statistic
              title={<span style={{ color: '#8b949e', fontSize: 12 }}>{text.deduplicated}</span>}
              value={deduplicatedRuns}
              prefix={<SafetyCertificateOutlined style={{ color: '#38bdf8', marginRight: 6 }} />}
              styles={{ content: { color: '#38bdf8', fontWeight: 700 } }}
            />
          </Card>
        </Col>
      </Row>

      {/* Main Content Tabs */}
      <Card
        variant="borderless"
        style={{
          background: '#161b22',
          borderRadius: '8px',
          border: '1px solid #30363d',
        }}
        styles={{ body: { padding: '16px' } }}
      >
        <Tabs
          activeKey={activeTab}
          onChange={selectTab}
          items={[
            {
              key: 'workflows',
              label: (
                <span style={{ fontSize: 14, fontWeight: 600 }}>
                  <ApartmentOutlined /> {text.playbooks} ({workflows.length})
                </span>
              ),
              children: (
                <Table
                  dataSource={workflows}
                  columns={workflowColumns}
                  rowKey="id"
                  loading={loading}
                  tableLayout="fixed" scroll={{ x: 900 }} pagination={{ pageSize: 10 }}
                  style={{ marginTop: 8 }}
                />
              ),
            },
            {
              key: 'executions',
              label: (
                <span style={{ fontSize: 14, fontWeight: 600 }}>
                  <SyncOutlined /> {text.executionHistory} ({executions.length})
                </span>
              ),
              children: (
                <Table
                  dataSource={executions}
                  columns={executionColumns}
                  rowKey="id"
                  loading={loading}
                  scroll={{ x: 'max-content' }} pagination={{ pageSize: 15 }}
                  style={{ marginTop: 8 }}
                />
              ),
            },
            ...(canRead ? [{ key: 'impact', label: impactText.impact,
              children: <WorkflowImpact key={metricsScope} /> },
            { key: 'evaluations', label: evaluationText.title,
              children: <WorkflowEvaluations key={metricsScope} workflows={workflows} canManage={canManage} /> },
            { key: 'locks', label: locksText.tab,
              children: <ResourceLocksPanel key={metricsScope} departmentId={activeDepartmentId} canManage={canManage} /> }] : []),
          ]}
        />
      </Card>

      {/* Run Workflow Modal */}
      <Modal
        title={
          <span style={{ color: '#f0f6fc', display: 'flex', alignItems: 'center', gap: 8 }}>
            <PlayCircleOutlined style={{ color: '#52c41a' }} />
            {playgroundMode ? text.playground : text.execute}: {runningWorkflow?.name}
          </span>
        }
        open={runModalOpen}
        onCancel={() => setRunModalOpen(false)}
        onOk={handleExecute}
        confirmLoading={executing}
        okText={playgroundMode ? text.runPlayground : text.launch}
        cancelText={text.cancel}
      >
        {playgroundMode && <Alert type="info" showIcon style={{ marginBottom: 16 }}
          message={text.exercise}
          description={text.exerciseHelp}
        />}
        <Form form={runForm} layout="vertical">
          {!playgroundMode && <Form.Item name="dispatch_mode" label={runText.mode} initialValue="local">
            <Select options={[{ value: 'local', label: runText.local }, { value: 'queue', label: runText.queue }]} />
          </Form.Item>}
          {!playgroundMode && <Alert type="info" showIcon message={runText.help} style={{ marginBottom: 16 }} />}

          <Collapse
            key={JSON.stringify([runModalOpen, playgroundMode, runningWorkflow?.id])}
            defaultActiveKey={playgroundMode ? ['payload'] : []}
            style={{ marginBottom: 16 }}
            items={[{
              key: 'payload',
              label: runText.advanced,
              forceRender: true,
              children: (
                <Form.Item
                  name="payload"
                  label={<span style={{ color: '#c9d1d9' }}>{text.payload}</span>}
                  tooltip={text.payloadHelp}
                >
                  <TextArea
                    rows={5}
                    placeholder='{\n  "target_branch": "main",\n  "issue_number": 42\n}'
                    style={{ fontFamily: 'monospace', fontSize: 12 }}
                  />
                </Form.Item>
              ),
            }]}
          />

          {!playgroundMode && <Form.Item
            name="force_rerun"
            valuePropName="checked"
            label={<span style={{ color: '#c9d1d9' }}>{text.forceRerun}</span>}
            tooltip={text.forceHelp}
          >
            <Switch checkedChildren={text.force} unCheckedChildren={text.cached} />
          </Form.Item>}
        </Form>
      </Modal>

      {/* Visual Canvas Graph Modal */}
      <Modal
        title={
          <span style={{ color: '#f0f6fc', display: 'flex', alignItems: 'center', gap: 8 }}>
            <ApartmentOutlined style={{ color: '#8b5cf6' }} />
            {text.canvas}: {selectedWorkflow?.name}
          </span>
        }
        open={canvasModalOpen}
        onCancel={() => setCanvasModalOpen(false)}
        footer={null}
        width={900}
      >
        {selectedWorkflow && (
          <WorkflowCanvasGraph
            workflowName={selectedWorkflow.name}
            steps={getParsedWorkflowSteps(selectedWorkflow)}
            waitingStepKeys={selectedExecution?.workflow_id === selectedWorkflow.id
              ? selectedExecution.step_runs?.filter(step => step.status === 'WAITING_APPROVAL').map(step => step.step_key)
              : undefined}
            channelBinding={selectedWorkflow.channel_binding}
            skills={[]}
            allowedMcps={[]}
            onDeleteStep={canManage ? handleDeleteStepFromCanvas : undefined}
          />
        )}
      </Modal>

      {/* View Playbook Definition Modal */}
      <Modal
        title={
          <span style={{ color: '#f0f6fc', display: 'flex', alignItems: 'center', gap: 8 }}>
            <CodeOutlined style={{ color: '#38bdf8' }} />
            {text.definition}: {selectedWorkflow?.name}
          </span>
        }
        open={viewDefModalOpen}
        onCancel={() => setViewDefModalOpen(false)}
        footer={[
          <Button
            key="copy"
            icon={<CopyOutlined />}
            onClick={() =>
              copyToClipboard(
                selectedWorkflow?.definition_yaml || selectedWorkflow?.definition_json || '',
                text.definition
              )
            }
          >
            {text.copy}
          </Button>,
          <Button key="close" type="primary" onClick={() => setViewDefModalOpen(false)}>
            {text.close}
          </Button>,
        ]}
        width={750}
      >
        <pre
          style={{
            background: '#0d1117',
            color: '#7ee787',
            padding: '16px',
            borderRadius: '6px',
            fontSize: '12px',
            fontFamily: 'monospace',
            maxHeight: '450px',
            overflow: 'auto',
          }}
        >
          {selectedWorkflow?.definition_yaml ||
            (selectedWorkflow?.definition_json
              ? formatWorkflowDefinition(selectedWorkflow.definition_json)
              : '')}
        </pre>
      </Modal>

      <WorkflowExecutionDrawer {...model} />
      {canRead && <DagApprovalsInbox open={approvalsOpen} onClose={() => setApprovalsOpen(false)} />}

      {/* Create Workflow Modal */}
      {historyWorkflow && <WorkflowHistoryDrawer key={historyWorkflow.id} workflow={historyWorkflow}
        onClose={() => setHistoryWorkflow(null)} />}
      {settingsWorkflow && <WorkflowSettingsDrawer key={settingsWorkflow.id} workflow={settingsWorkflow}
        onClose={() => setSettingsWorkflow(null)} onSaved={() => { void loadData(); }} />}
    </div>
  );
};
export default WorkflowsPage;
