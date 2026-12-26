import { useState } from 'react';
import { Alert, Button, Checkbox, Input, Modal, Space, Typography } from 'antd';
import { usePermissions } from '../../hooks/usePermissions';
import { useWorkflowImpactText } from '../../i18n/workflowImpact';
import { reconcileWorkflowImpact } from '../../services/workflowsApi';

export function PrImpactReconcile({ executionId, evidenceId }: { executionId: string; evidenceId: string }) {
  const text = useWorkflowImpactText();
  const { canOperate } = usePermissions();
  const [open, setOpen] = useState(false);
  const [candidate, setCandidate] = useState('');
  const [discover, setDiscover] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [result, setResult] = useState<Awaited<ReturnType<typeof reconcileWorkflowImpact>>['data']>();
  const normalized = candidate.trim().toLowerCase();
  const invalid = !discover && normalized !== '' && !/^[0-9a-f]{40}$/.test(normalized);

  if (!canOperate) return null;

  const reconcile = async () => {
    if (invalid || pending) return;
    setPending(true);
    setFailed(false);
    setResult(undefined);
    try {
      const { data } = await reconcileWorkflowImpact(
        executionId, evidenceId, discover ? undefined : normalized || undefined, discover,
      );
      setResult(data);
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  };

  return <>
    <Button size="small" onClick={() => setOpen(true)}>{text.reconcile}</Button>
    <Modal open={open} title={text.reconcile} okText={text.refresh} cancelText={text.cancel}
      confirmLoading={pending} okButtonProps={{ disabled: invalid }} onOk={() => void reconcile()}
      onCancel={() => { if (!pending) setOpen(false); }}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Checkbox checked={discover} disabled={pending} onChange={event => setDiscover(event.target.checked)}>
          {text.discover}
        </Checkbox>
        <Input aria-label={text.candidate} placeholder={text.candidate} dir="ltr" maxLength={40}
          disabled={pending || discover} status={invalid ? 'error' : undefined}
          value={candidate} onChange={event => setCandidate(event.target.value)} />
        {invalid && <Typography.Text type="danger">{text.candidateInvalid}</Typography.Text>}
        {failed && <Alert type="error" message={text.reconcileFailed} />}
        {result && <Alert type={result.revert_verified === false || result.review_page_partial
          || result.revert_scan_partial ? 'warning' : 'success'}
          message={result.revert_verified === true ? text.verified : result.revert_verified === false
            ? text.unverified : text.reconciled}
          description={[result.review_page_partial && text.partial, result.revert_scan_partial && text.revertScanPartial]
            .filter(Boolean).join(' ') || undefined} />}
      </Space>
    </Modal>
  </>;
}
