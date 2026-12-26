import { Alert, Button, Checkbox, Col, Form, InputNumber, Row, Select, Space, Typography } from 'antd';
import { useWorkflowChatText } from '../../i18n/workflowChat';
import type { WorkflowStep } from './workflowBuilderTypes';

const externalActions = ['workspace', 'shared_workspace', 'channel_action', 'human_approval', 'dag_approval',
  'pr_write_approval', 'open_pr_source', 'discover_open_prs_author', 'required_outcome', 'reviewerAgentId'];
const retryChoices = [0, 1, 2, 3].map(value => ({ value, label: String(value) }));
const scriptParams = new Set(['script', 'workspace', 'checkout_sources', 'agentId']);

export function WorkflowStepAttemptFields({ step, workflowBackend, workflowRestricted, sharedWorkflow, onChange }: {
  step: WorkflowStep;
  workflowBackend: unknown;
  workflowRestricted: boolean;
  sharedWorkflow: boolean;
  onChange: (patch: Partial<WorkflowStep>) => void;
}) {
  const text = useWorkflowChatText();
  const params = step.params ?? {};
  const hasParam = (key: string) => Object.prototype.hasOwnProperty.call(params, key);
  const backend = hasParam('execution_backend') ? params.execution_backend : workflowBackend;
  const scriptEligible = step.type === 'script.run' && !sharedWorkflow && !step.mcp_servers?.length
    && !step.skills?.length && Boolean(params.script) && Object.keys(params).every(key => scriptParams.has(key))
    && (params.checkout_sources ? !params.workspace : params.workspace?.mode === 'read');
  const eligible = scriptEligible || !workflowRestricted && step.type == null && !step.mcp_servers?.length
    && (backend === undefined || backend === 'direct_api') && !externalActions.some(hasParam);
  const retries = step.max_retries ?? 0;

  if (!eligible) {
    if (!retries && !step.retry_backoff_seconds && !step.allow_failure) return null;
    return <Alert type="warning" showIcon message={text.attemptsUnavailable}
      action={<Button size="small" onClick={() => onChange({
        max_retries: undefined, retry_backoff_seconds: undefined, allow_failure: undefined,
      })}>{text.clearAttempts}</Button>} style={{ marginBlock: 8 }} />;
  }

  return (
    <Space direction="vertical" size={4} style={{ width: '100%', marginBlock: 8 }}>
      <Row gutter={8}>
        <Col xs={24} sm={12}>
          <Form.Item label={text.maxRetries} style={{ marginBottom: 0 }}>
            <Select aria-label={text.maxRetries} size="small" value={retries} options={retryChoices}
              onChange={value => onChange(value ? { max_retries: value }
                : { max_retries: undefined, retry_backoff_seconds: undefined })} />
          </Form.Item>
        </Col>
        <Col xs={24} sm={12}>
          <Form.Item label={text.retryDelay} style={{ marginBottom: 0 }}>
            <InputNumber aria-label={text.retryDelay} size="small" min={0} max={60} precision={0}
              disabled={retries === 0} value={step.retry_backoff_seconds ?? 0}
              onChange={value => {
                if (value == null || (Number.isInteger(value) && value >= 0 && value <= 60)) {
                  onChange({ retry_backoff_seconds: value || undefined });
                }
              }} />
          </Form.Item>
        </Col>
      </Row>
      <Typography.Text type="secondary">{scriptEligible ? text.scriptRetryHint : text.retryLimitHint}</Typography.Text>
      <Checkbox checked={step.allow_failure === true}
        onChange={event => onChange({ allow_failure: event.target.checked || undefined })}>{text.allowFailure}</Checkbox>
      {step.allow_failure && <Typography.Text type="secondary">
        {scriptEligible ? text.scriptAllowFailureHint : text.allowFailureHint}
      </Typography.Text>}
    </Space>
  );
}
