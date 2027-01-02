import { useChannelApprovalsText } from '../../i18n/channelApprovals';
import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, ConfigProvider, Descriptions, Drawer, Modal, Space, Table, Tabs, Tag, Typography } from 'antd';
import { Link } from 'react-router-dom';
import { TerminalApprovalsInbox } from './TerminalApprovalsInbox';
import { WorkflowApprovalPanel } from './WorkflowApprovalPanel';
import { useAuth } from '../../context/AuthContext';
import { useTranslation } from '../../i18n';
import { useDagApprovalsText } from '../../i18n/dagApprovals';
import { decideDagApproval, listDagApprovals, type ApprovalView, type DagApproval } from '../../services/dagApprovalsApi';
import { getIsolatedReview, decideIsolatedReview } from '../../services/dagApprovalsApi';

export function DagApprovalsInbox({ open = true, onClose, execution }: {
  open?: boolean; onClose: () => void; execution?: { id: string; department_id?: string | null };
}) {
  const t = useDagApprovalsText();
  const { dir } = useTranslation();
  const { activeDepartmentId, organization, user } = useAuth();
  if (!organization || !user) return null;
  const department = execution ? execution.department_id : activeDepartmentId;
  return <ConfigProvider direction={dir}>
    <Drawer open={open} size="large" title={execution ? t.runApprovals : t.title} onClose={onClose}>
      <ApprovalLists key={JSON.stringify([organization.id, user.id, user.role, department, execution?.id])}
        department={department} execution={execution} active={open} />
    </Drawer>
  </ConfigProvider>;
}

function ApprovalLists({ department, execution, active }: {
  department?: string | null; execution?: { id: string }; active: boolean;
}) {
  const t = useDagApprovalsText();
  const [view, setView] = useState<ApprovalView>('pending');
  const [deciding, setDeciding] = useState(false);
  const terminal = execution && <WorkflowApprovalPanel executionId={execution.id} refresh={0}
    emptyMessage={t.emptyTerminal} />;
  if (!department) return terminal || <Alert type="info" title={t.selectDepartment} />;
  const checkpoints = <Inbox key={view} department={department} executionId={execution?.id}
    view={view} active={active} onDecisionBusy={setDeciding} />;
  const views = <Tabs activeKey={view} onChange={key => {
    if (!deciding && (key === 'pending' || key === 'history')) setView(key);
  }} items={[{ key: 'pending', label: t.pending }, { key: 'history', label: t.history }]} />;
  return <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
    {views}
    <Card size="small" title={t.checkpoints}>{checkpoints}</Card>
    <Card size="small" title={t.terminal}><TerminalApprovalsInbox key={view} department={department} view={view} active={active} executionId={execution?.id} /></Card>
  </Space>;
}

const statusColors = { PENDING: 'gold', APPROVED: 'green', REJECTED: 'red', TIMED_OUT: 'default' };

function Inbox({ department, executionId, view, active, onDecisionBusy }: {
  department: string; executionId?: string; view: ApprovalView; active: boolean; onDecisionBusy: (busy: boolean) => void;
}) {
  const t = useDagApprovalsText();
  const channel = useChannelApprovalsText();
  const { locale } = useTranslation();
  const [rows, setRows] = useState<DagApproval[]>([]);
  const [cursors, setCursors] = useState<string[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<'loadError' | 'decisionError' | 'recorded'>();
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [reviewed, setSelected] = useState<DagApproval>();
  const mutation = useRef<AbortController | undefined>(undefined);
  const current = reviewed && rows.find(row => row.id === reviewed.id);
  const selected = current ?? reviewed;
  const [proof, setProof] = useState<{ id: string; text: string }>();
  const isolatedId = detailsOpen && active && view === 'pending' && current?.isolated ? current.id : undefined;
  const ready = !current?.isolated || (!!isolatedId && proof?.id === isolatedId);
  const canDecide = view === 'pending' && current?.can_decide && ready;
  useEffect(() => {
    setProof(undefined);
    if (!isolatedId || !reviewed) return;
    const request = new AbortController();
    void getIsolatedReview(reviewed, request.signal).then(({ data }) => {
      if (request.signal.aborted) return;
      if (data.state !== 'WAITING_APPROVAL' || data.evidence_sha256 !== isolatedId || !data.evidence) {
        setNotice('loadError');
        return;
      }
      const text = JSON.stringify(data.evidence, null, 2).replace(/[\u202a-\u202e\u2066-\u2069]/g,
        char => '\\u' + char.charCodeAt(0).toString(16));
      setProof({ id: isolatedId, text });
    }).catch(() => { if (!request.signal.aborted) setNotice('loadError'); });
    return () => request.abort();
  }, [isolatedId, reviewed, department]);
  const after = cursors[cursors.length - 1];
  useEffect(() => () => mutation.current?.abort(), []);
  useEffect(() => {
    if (!active) return;
    const request = new AbortController();
    setLoading(true);
    setNotice(previous => previous === 'loadError' ? undefined : previous);
    const load = () => listDagApprovals(department, after, request.signal, view, executionId).then(({ data }) => {
      if (!request.signal.aborted) { setNotice(previous => previous === 'loadError' ? undefined : previous); setRows(data.items); setNext(data.next_after); }
    }).catch(() => { if (!request.signal.aborted) setNotice('loadError'); })
      .finally(() => { if (!request.signal.aborted) setLoading(false); });
    let fetching = false;
    const refreshRows = async () => {
      if (fetching || document.visibilityState === 'hidden') return;
      fetching = true;
      try { await load(); } finally { fetching = false; }
    };
    void refreshRows();
    const timer = window.setInterval(() => void refreshRows(), 10_000);
    return () => { window.clearInterval(timer); request.abort(); };
  }, [department, after, reload, view, executionId, active]);

  const decide = async (approve: boolean) => {
    if (!selected || !canDecide || mutation.current) return;
    const request = new AbortController();
    mutation.current = request;
    setBusy(true); onDecisionBusy(true); setNotice(undefined);
    try {
      const state = selected.isolated
        ? (await decideIsolatedReview(selected, approve, request.signal)).data.state
        : (await decideDagApproval(department, selected.id, approve, request.signal)).data.status;
      if (!request.signal.aborted) setNotice(state === 'TIMED_OUT' ? 'decisionError' : 'recorded');
    } catch {
      if (!request.signal.aborted) setNotice('decisionError');
    } finally {
      if (!request.signal.aborted) {
        mutation.current = undefined;
        setBusy(false); onDecisionBusy(false); setDetailsOpen(false); setReload(value => value + 1);
      }
    }
  };
  const date = (seconds: number) => new Date(seconds * 1000).toLocaleString(locale);
  return <Space orientation="vertical" style={{ width: '100%' }}>
    {notice && <Alert type={notice === 'recorded' ? 'success' : 'error'} title={t[notice]} showIcon />}
    <Button disabled={busy || loading} onClick={() => { setNotice(undefined); setCursors([]); setReload(value => value + 1); }}>{t.refresh}</Button>
    <Table<DagApproval> rowKey="id" dataSource={rows} pagination={false} loading={loading}
      scroll={{ x: 'max-content' }} locale={{ emptyText: view === 'history' ? t.emptyHistory : t.empty }} columns={[
        { title: t.workflow, dataIndex: 'workflow_name' },
        { title: t.step, render: (_, item) => <bdi>{item.step_key}</bdi> },
        { title: t.status, render: (_, item) => <Tag color={statusColors[item.status]}>{t[item.status]}</Tag> },
        { title: channel.source, render: (_, item) => item.decision_source === 'telegram'
          ? channel.telegram : item.decision_source === 'slack' ? channel.slack : item.decision_source === 'dashboard' ? channel.dashboardSource : '—' },
        { title: view === 'history' ? t.decidedAt : t.expires, render: (_, item) => {
          const value = view === 'history' ? item.decided_at : item.expires_at;
          return <bdi>{value != null ? date(value) : '—'}</bdi>;
        } },
        { title: t.votes, render: (_, item) => <bdi>{item.approvals}/{item.quorum}</bdi> },
        { key: 'review', render: (_, item) => <Button onClick={() => { setSelected(item); setDetailsOpen(true); }}>{t.review}</Button> },
      ]} />
    {(after || next) && <Space>
      <Button disabled={busy || loading || !after} onClick={() => setCursors(items => items.slice(0, -1))}>{t.previous}</Button>
      <Button disabled={busy || loading || !next} onClick={() => { if (next) setCursors(items => [...items, next]); }}>{t.next}</Button>
    </Space>}
    {selected && <Modal open={detailsOpen} title={t.review} afterClose={() => setSelected(undefined)}
      onCancel={() => { if (!busy) setDetailsOpen(false); }}
      footer={<Space wrap>
        <Button disabled={busy} onClick={() => setDetailsOpen(false)}>{t.close}</Button>
        {canDecide && <>
          <Button danger disabled={busy} onClick={() => void decide(false)}>{t.reject}</Button>
          <Button type="primary" loading={busy} onClick={() => void decide(true)}>{t.approve}</Button>
        </>}
      </Space>}>
      {view === 'pending' && !current && <Alert type="info" title={t.noLongerPending} />}
      {view === 'pending' && current && !current.can_decide && <Alert type="info" showIcon
        title={current.my_vote ? t.voteAlreadyRecorded : t.readOnlyDecision} />}
      <Descriptions column={1} items={[
        { key: 'workflow', label: t.workflow, children: selected.workflow_name },
        { key: 'step', label: t.step, children: <bdi>{selected.step_key}</bdi> },
        { key: 'mode', label: t.policyMode, children: selected.mode === 'CONTINUATION' ? t.continuation : t.independent },
        { key: 'status', label: t.status, children: current || view === 'history'
          ? <Tag color={statusColors[selected.status]}>{t[selected.status]}</Tag> : '—' },
        { key: 'votes', label: t.votes, children: <bdi>{selected.approvals}/{selected.quorum}</bdi> },
        { key: 'decision', label: t.decidedAt, children: selected.decided_at != null ? <bdi>{date(selected.decided_at)}</bdi> : '—' },
        { key: 'personal', label: t.myVote, children: selected.my_vote ? t[selected.my_vote] : '—' },
        { key: 'expires', label: t.expires, children: <bdi>{date(selected.expires_at)}</bdi> },
        { key: 'roles', label: t.roles, children: <bdi>{selected.approver_roles.join(', ')}</bdi> },
        { key: 'cost', label: t.cost, children: new Intl.NumberFormat(locale, {
          style: 'currency', currency: 'USD', maximumFractionDigits: 6,
        }).format(selected.cost_usd) },
      ]} />
      {isolatedId && proof?.id === isolatedId && <pre dir="ltr" style={{
        whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: '50vh', overflow: 'auto',
      }}>{proof.text}</pre>}
      {isolatedId && !ready && notice === 'loadError' && <Alert type="error" title={t.loadError} />}
      {selected.outputs.map(output => <section key={output.step_key}>
        <Typography.Text strong><bdi>{output.step_key}</bdi>{output.truncated ? ` · ${t.truncated}` : ''}</Typography.Text>
        <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }} dir="auto">{output.excerpt}</pre>
      </section>)}
      {selected.omitted_outputs > 0 && <p>{t.omitted}: {selected.omitted_outputs}</p>}
      {!executionId && <Link to={`/workflows/${encodeURIComponent(selected.workflow_id)}/logs?execution=${encodeURIComponent(selected.execution_id)}`}>{t.logs}</Link>}
    </Modal>}
  </Space>;
}
