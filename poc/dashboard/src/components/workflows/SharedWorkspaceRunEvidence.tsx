import { useState } from 'react';
import { Alert, Button, Card, Descriptions, Space, Tag, Typography } from 'antd';
import { useSharedWorkspaceText } from '../../i18n/sharedWorkspace';
import type { SharedWorkspaceEvidence } from '../../types/mcp';
import { PrImpactReconcile } from './PrImpactReconcile';

const DRAFT_URL = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/pull\/[1-9][0-9]*$/;
const checkColor = { PENDING: 'processing', PASSED: 'success', FAILED: 'error', ABORTED: 'warning' };

export function SharedWorkspaceRunEvidence({ evidence, runStatus, onReconcile, executionId }: {
  evidence: SharedWorkspaceEvidence;
  runStatus: string;
  onReconcile?: () => Promise<void>;
  executionId?: string;
}) {
  const text = useSharedWorkspaceText();
  const [reconciling, setReconciling] = useState(false);
  const [reconcileFailed, setReconcileFailed] = useState(false);
  const { publication } = evidence;
  const isInFlight = publication?.state === 'PUSH_IN_FLIGHT' || publication?.state === 'PR_IN_FLIGHT';
  const outcomeUnknown = isInFlight && !['RUNNING', 'PENDING', 'QUEUED'].includes(runStatus);
  const draftUrl = publication?.state === 'PR_CONFIRMED'
    && publication.pull_request_url && DRAFT_URL.test(publication.pull_request_url)
    ? publication.pull_request_url : null;

  const reconcile = async () => {
    if (!onReconcile || reconciling) return;
    setReconcileFailed(false);
    setReconciling(true);
    try {
      await onReconcile();
    } catch {
      setReconcileFailed(true);
    } finally {
      setReconciling(false);
    }
  };

  return <Card size="small" title={text.title}
    extra={<Tag color={evidence.state === 'FENCED' ? 'warning' : 'default'}>{text.workspaceStates[evidence.state]}</Tag>}>
    <Space direction="vertical" style={{ width: '100%' }}>
      <Descriptions size="small" column={{ xs: 1, sm: 2 }}>
        <Descriptions.Item label={text.repository}><code dir="ltr">{evidence.repository}</code></Descriptions.Item>
        {evidence.base_commit && <Descriptions.Item label={text.baseCommit}>
          <Typography.Text code copyable>{evidence.base_commit}</Typography.Text>
        </Descriptions.Item>}
        {evidence.base_branch && <Descriptions.Item label={text.baseBranch}><code dir="ltr">{evidence.base_branch}</code></Descriptions.Item>}
        {evidence.frozen_digest && <Descriptions.Item label={text.frozenRevision}>
          <Typography.Text dir="ltr" code copyable>{evidence.frozen_digest}</Typography.Text>
        </Descriptions.Item>}
      </Descriptions>
      {evidence.state === 'FENCED' && <Alert type="warning" showIcon message={text.fenced} />}
      <Typography.Text strong>{text.verification}</Typography.Text>
      {evidence.verifications.length === 0
        ? <Typography.Text type="secondary">{text.noChecks}</Typography.Text>
        : evidence.verifications.map(check => <Space wrap key={check.step_key}>
          <code dir="ltr">{check.step_key}</code>
          <Tag color={checkColor[check.state]}>{text.verificationStates[check.state]}</Tag>
          {check.exit_code !== null && <Typography.Text type="secondary">{text.exitCode} {check.exit_code}</Typography.Text>}
        </Space>)}
      {evidence.verifications_truncated && <Typography.Text type="secondary">{text.moreChecks}</Typography.Text>}
      {evidence.approval_state && <Space wrap>
        <Typography.Text strong>{text.approval}</Typography.Text>
        <Tag>{text.approvalStates[evidence.approval_state]}</Tag>
      </Space>}
      {publication && <>
        <Typography.Text strong>{text.publication}</Typography.Text>
        <Tag color={outcomeUnknown ? 'warning' : draftUrl ? 'success' : 'processing'}>
          {text.publicationStates[publication.state]}
        </Tag>
        {outcomeUnknown && <Alert type="warning" showIcon message={text.unknown} />}
        {outcomeUnknown && onReconcile && <Button loading={reconciling} onClick={() => void reconcile()}>
          {text.reconcile}
        </Button>}
        {outcomeUnknown && reconcileFailed && <Alert type="error" message={text.reconcileFailed} />}
        <Descriptions size="small" column={{ xs: 1, sm: 2 }}>
          <Descriptions.Item label={text.publishedCommit}>
            <Typography.Text dir="ltr" code copyable>{publication.commit_oid}</Typography.Text>
          </Descriptions.Item>
          <Descriptions.Item label={text.changeCount}>{publication.changed_files}</Descriptions.Item>
        </Descriptions>
        {draftUrl && <Typography.Link href={draftUrl} target="_blank" rel="noopener noreferrer">
          {text.draftLink} #{publication.pull_request_number}
        </Typography.Link>}
        {draftUrl && executionId && <PrImpactReconcile executionId={executionId} evidenceId={executionId} />}
      </>}
    </Space>
  </Card>;
}
