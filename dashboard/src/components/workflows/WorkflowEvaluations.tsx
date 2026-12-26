import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Select, Space, Table, Tooltip, Typography } from 'antd';
import { useWorkflowEvaluationText } from '../../i18n/workflowEvaluation';
import {
  getWorkflowEvaluations, sampleWorkflowEvaluations, type EvaluationComparison, type EvaluationGroup,
} from '../../services/workflowEvaluationApi';

type WorkflowChoice = { id: string; name: string };

export function WorkflowEvaluations({ workflows, canManage }: { workflows: WorkflowChoice[]; canManage: boolean }) {
  const text = useWorkflowEvaluationText();
  const [selected, setSelected] = useState<string>();
  const workflowId = workflows.find(row => row.id === selected)?.id ?? workflows[0]?.id;
  return (
    <Space direction="vertical" style={{ width: '100%' }}>
      <Select aria-label={text.workflow} value={workflowId} onChange={setSelected} style={{ minWidth: 200 }}
        options={workflows.map(row => ({ value: row.id, label: row.name }))} />
      {workflowId && <RevisionEvaluation key={workflowId} workflowId={workflowId} canManage={canManage} />}
    </Space>
  );
}

function RevisionEvaluation({ workflowId, canManage }: { workflowId: string; canManage: boolean }) {
  const text = useWorkflowEvaluationText();
  const [data, setData] = useState<EvaluationComparison>();
  const [versions, setVersions] = useState<number[]>([]);
  const [sampleSize, setSampleSize] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [sampling, setSampling] = useState(false);
  const [sampleResult, setSampleResult] = useState<Awaited<ReturnType<typeof sampleWorkflowEvaluations>>['data']>();
  const [sampleFailed, setSampleFailed] = useState(false);
  const sampleController = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => sampleController.current?.abort(), [workflowId]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadFailed(false);
    void getWorkflowEvaluations(workflowId, controller.signal).then(response => {
      if (!controller.signal.aborted) setData(response.data);
    }).catch(() => {
      if (!controller.signal.aborted) setLoadFailed(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [workflowId, refresh]);

  const sample = async () => {
    if (!versions.length || sampling) return;
    const controller = new AbortController();
    sampleController.current = controller;
    setSampling(true);
    setSampleResult(undefined);
    setSampleFailed(false);
    try {
      const response = await sampleWorkflowEvaluations(workflowId, versions, sampleSize, controller.signal);
      if (!controller.signal.aborted) setSampleResult(response.data);
    } catch {
      if (!controller.signal.aborted) setSampleFailed(true);
    } finally {
      if (!controller.signal.aborted) {
        sampleController.current = undefined;
        setSampling(false);
        setRefresh(value => value + 1);
      }
    }
  };

  return <Space direction="vertical" style={{ width: '100%' }}>
    <Typography.Text type="secondary">{text.groupHelp}</Typography.Text>
    {canManage && Boolean(data?.revisions.length) && <Space wrap>
      <Select mode="multiple" maxCount={2} aria-label={text.revisions} placeholder={text.revisions}
        style={{ minWidth: 230 }} value={versions} onChange={setVersions} disabled={sampling}
        options={data?.revisions.map(row => ({
          value: row.workflow_revision, label: `${text.revision} ${row.workflow_revision} (${row.eligible_runs})`,
        }))} />
      <Select aria-label={text.sampleSize} value={sampleSize} onChange={setSampleSize} disabled={sampling}
        options={[1, 2, 3].map(value => ({ value, label: `${text.sampleSize} ${value}` }))} />
      <Button type="primary" disabled={!versions.length} loading={sampling} onClick={() => void sample()}>{text.evaluate}</Button>
    </Space>}
    {loadFailed && <Alert type="error" message={text.error} />}
    {sampleFailed && <Alert type="error" message={text.failedSample} />}
    {sampleResult && <Alert type="info" message={text.result(
      sampleResult.scored, sampleResult.existing, sampleResult.failed, sampleResult.ineligible,
    )} />}
    <Table<EvaluationGroup> loading={loading} dataSource={data?.groups || []} locale={{ emptyText: text.empty }}
      rowKey={row => JSON.stringify([row.rubric_sha256, row.provider, row.model, row.workflow_revision])}
      pagination={{ pageSize: 10 }} scroll={{ x: 'max-content' }}
      columns={[
        { title: text.rubric, render: (_, row) => <Tooltip title={row.rubric_sha256}><bdi>{row.rubric_sha256.slice(0, 12)}</bdi></Tooltip> },
        { title: text.judge, render: (_, row) => <bdi>{row.provider} / {row.model}</bdi> },
        { title: text.revision, dataIndex: 'workflow_revision' },
        { title: text.score, dataIndex: 'mean_score', render: value => value ?? '—' },
        { title: text.scored, dataIndex: 'scored' },
        { title: text.failed, dataIndex: 'failed' },
        { title: text.running, dataIndex: 'running' },
      ]} />
  </Space>;
}
