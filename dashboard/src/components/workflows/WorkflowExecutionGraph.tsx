import { Button, Card, Space, Tag, Typography } from 'antd';
import { useWorkflowRunText } from '../../i18n/workflowRun';
import type { WorkflowExecution } from '../../types/mcp';

const colors: Partial<Record<string, string>> = {
  QUEUED: 'warning', RUNNING: 'processing', WAITING_APPROVAL: 'gold', WAITING_INPUT: 'gold',
  COMPLETED: 'success', FAILED: 'error', CANCELLED: 'default', SKIPPED: 'default',
};

export function WorkflowExecutionGraph({
  execution,
  onSelectStep,
}: {
  execution: WorkflowExecution;
  onSelectStep: (id: string) => void;
}) {
  const copy = useWorkflowRunText();
  const graph = execution.run_graph;
  if (!graph) return null;
  // Step rows are supplied in chronological order. Show the most recent row for each key.
  const observed = new Map(execution.step_runs?.map(step => [step.step_key, step] as const));

  return (
    <Card size="small" title={copy.runGraph} extra={<Tag>{copy.graphRevision} {graph.revision}</Tag>}>
      <div style={{ display: 'flex', gap: 16, overflowX: 'auto', paddingBlockEnd: 4 }}>
        {graph.stages.map((stage, index) => (
          <div key={index} style={{ flex: '0 0 220px' }}>
            <Typography.Text type="secondary">{copy.graphStage} {index + 1}</Typography.Text>
            <Space direction="vertical" size={6} style={{ width: '100%', marginBlockStart: 6 }}>
              {stage.map(node => {
                const step = observed.get(node.key);
                const required = node.depends_on.filter(key => !node.conditional_dependencies?.includes(key));
                return (
                  <div key={node.key} style={{ border: '1px solid #30363d', borderRadius: 8, padding: 8 }}>
                    <Space wrap size={4}>
                      {step
                        ? <Button size="small" type="link" onClick={() => onSelectStep(step.id)}
                            style={{ maxWidth: '100%', paddingInline: 0, whiteSpace: 'normal', height: 'auto' }}>
                            <bdi style={{ overflowWrap: 'anywhere' }}>{node.key}</bdi>
                          </Button>
                        : <Typography.Text style={{ overflowWrap: 'anywhere' }}><bdi>{node.key}</bdi></Typography.Text>}
                      <Tag color={step ? colors[step.status] : undefined} style={{ marginInlineEnd: 0 }}>
                        {step?.status === 'SKIPPED' ? copy.graphSkipped : step?.status || copy.graphNotStarted}
                      </Tag>
                      {node.has_condition && <Tag>{copy.graphHasCondition}</Tag>}
                    </Space>
                    {required.length > 0 && (
                      <div style={{ fontSize: 11, overflowWrap: 'anywhere' }}>
                        <Typography.Text type="secondary">
                          {copy.graphDependsOn} <bdi>{required.join(', ')}</bdi>
                        </Typography.Text>
                      </div>
                    )}
                    {!!node.conditional_dependencies?.length && (
                      <div style={{ fontSize: 11, overflowWrap: 'anywhere' }}>
                        <Typography.Text type="secondary">
                          {copy.graphConditionalDependency} <bdi>{node.conditional_dependencies.join(', ')}</bdi>
                        </Typography.Text>
                      </div>
                    )}
                    {step?.status === 'SKIPPED' && step.error_message && (
                      <Typography.Text type="secondary" style={{ display: 'block', fontSize: 11 }}>
                        {step.error_message}
                      </Typography.Text>
                    )}
                  </div>
                );
              })}
            </Space>
          </div>
        ))}
      </div>
    </Card>
  );
}
