import { Alert, Button, Modal, Spin, Typography } from 'antd';
import { isAxiosError } from 'axios';
import { useEffect, useRef, useState } from 'react';
import { useRepositoryBrowserText } from '../../i18n/repositoryBrowser';
import { getWorkflowPrDiff, type WorkflowPrDiff, type WorkflowPrDiffTarget } from '../../services/workflowsApi';
import { UnifiedDiffView } from './UnifiedDiffView';

export function PrDiffViewer({ target }: { target: WorkflowPrDiffTarget }) {
  return <ScopedPrDiffViewer key={JSON.stringify(target)} target={target} />;
}

function ScopedPrDiffViewer({ target }: { target: WorkflowPrDiffTarget }) {
  const copy = useRepositoryBrowserText();
  const [open, setOpen] = useState(false);
  const [diff, setDiff] = useState<WorkflowPrDiff>();
  const [error, setError] = useState<'changed' | 'unavailable'>();
  const active = useRef<AbortController>(null);
  useEffect(() => () => active.current?.abort(), []);

  function close() {
    active.current?.abort();
    setOpen(false);
    setDiff(undefined);
    setError(undefined);
  }

  function load() {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setDiff(undefined);
    setError(undefined);
    setOpen(true);
    void getWorkflowPrDiff(target, controller.signal)
      .then(({ data }) => { if (!controller.signal.aborted) setDiff(data); })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setError(isAxiosError(reason) && reason.response?.status === 409 ? 'changed' : 'unavailable');
      });
  }

  return <>
    <Button size="small" onClick={load}>{copy.openDiff}</Button>
    <Modal open={open} title={copy.title} footer={null} width={900} onCancel={close} destroyOnHidden>
      {!diff && !error && <Spin />}
      {error && <Alert type="warning" message={error === 'changed' ? copy.diffChanged : copy.diffError} />}
      {diff?.partial && <Alert type="warning" message={copy.diffPartial} />}
      {diff && !diff.files.length && <Typography.Paragraph>{copy.noFiles}</Typography.Paragraph>}
      {diff?.files.map((file, index) => file.patch === null
        ? <Typography.Paragraph key={index}><bdi dir="ltr">{file.path}</bdi> · {copy.noPatch}</Typography.Paragraph>
        : <UnifiedDiffView key={index} value={file} />)}
    </Modal>
  </>;
}
