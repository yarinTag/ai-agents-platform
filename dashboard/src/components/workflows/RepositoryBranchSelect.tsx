import { AutoComplete, Button, Input, Spin, Typography } from 'antd';
import { useEffect, useState } from 'react';
import { useRepositoryBrowserText } from '../../i18n/repositoryBrowser';
import { getRepositoryBranches } from '../../services/mcpApi';

interface Props {
  connectorId: string;
  repository: string;
  departmentId?: string | null;
  label: string;
  value?: string | null;
  onChange: (value: string | null) => void;
}

export function RepositoryBranchSelect(props: Props) {
  const { connectorId, repository, departmentId } = props;
  return <ScopedBranchSelect key={JSON.stringify([connectorId, repository, departmentId])} {...props} />;
}

function ScopedBranchSelect({ connectorId, repository, departmentId, label, value, onChange }: Props) {
  const copy = useRepositoryBrowserText();
  const [request, setRequest] = useState(0);
  const [result, setResult] = useState<{ branches: string[]; partial: boolean }>();
  const [failed, setFailed] = useState(false);
  const enabled = Boolean(connectorId && repository && departmentId);
  useEffect(() => {
    if (!request || !connectorId || !repository || !departmentId) return;
    const controller = new AbortController();
    void getRepositoryBranches(connectorId, repository, departmentId, controller.signal)
      .then(({ data }) => { if (!controller.signal.aborted) setResult(data); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [connectorId, departmentId, repository, request]);

  function load() {
    setFailed(false);
    setRequest(attempt => attempt + 1);
  }

  return <>
    <AutoComplete aria-label={label} placeholder={label} style={{ width: '100%' }} allowClear
      value={value ?? ''} onFocus={() => { if (enabled && !request) load(); }}
      onChange={ref => onChange(ref || null)}
      notFoundContent={enabled && !result && !failed ? <Spin size="small" /> : null}
      options={result?.branches.map(branch => ({ value: branch, label: <bdi dir="ltr">{branch}</bdi> }))}
      filterOption={(input, option) => Boolean(option?.value.toLowerCase().includes(input.toLowerCase()))}>
      <Input dir="ltr" maxLength={200} />
    </AutoComplete>
    {(failed || result?.partial) && <Typography.Text role="status" type="secondary">
      {failed ? copy.branchError : copy.branchPartial}
    </Typography.Text>}
    {failed && <Button type="link" size="small" onClick={load}>{copy.retryBranches}</Button>}
  </>;
}
