import { useState } from 'react';
import { Alert, Button, Popconfirm, Space } from 'antd';
import { useSharedWorkspaceText } from '../../i18n/sharedWorkspace';
import { recoverSharedWorkspace } from '../../services/workflowsApi';

export function SharedWorkspaceRecoveryAction({ executionId, refresh }: {
  executionId: string;
  refresh: () => void;
}) {
  const text = useSharedWorkspaceText();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const recover = async () => {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try {
      await recoverSharedWorkspace(executionId);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
      // An interrupted run can become FAILED even if resource cleanup remains unresolved.
      refresh();
    }
  };

  return <Space direction="vertical">
    <Popconfirm title={text.recoverPrompt} description={text.recoverDetails} onConfirm={recover}>
      <Button loading={busy}>{text.recover}</Button>
    </Popconfirm>
    {failed && <Alert type="warning" showIcon message={text.recoveryFailed} />}
  </Space>;
}
