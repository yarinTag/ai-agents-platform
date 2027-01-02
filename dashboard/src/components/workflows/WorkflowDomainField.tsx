import { useEffect, useRef, useState } from 'react';
import { Button, Input, Select, Space, Typography } from 'antd';
import { useTranslation } from '../../i18n';
import { usePermissions } from '../../hooks/usePermissions';
import { agentEnvironmentsApi as api, type AgentDomainSummary } from '../../services/agentEnvironmentsApi';

export function WorkflowDomainField({ department, agent, value, onChange }: {
  department: string; agent: string; value?: string; onChange: (id?: string) => void;
}) {
  const { dir } = useTranslation();
  const he = dir === 'rtl';
  const manager = usePermissions().rank >= 3;
  const [domains, setDomains] = useState<AgentDomainSummary[]>([]);
  const [name, setName] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef(0);
  const select = useRef(onChange);
  select.current = onChange;
  const load = async () => {
    const id = ++request.current;
    setBusy(true);
    setFailed(false);
    try {
      const data = await api.listDomains(department);
      if (id === request.current) setDomains(data.filter(d => d.agent_id === agent && d.project_id === null));
    } catch {
      if (id === request.current) { setFailed(true); setDomains([]); }
    } finally {
      if (id === request.current) setBusy(false);
    }
  };
  useEffect(() => () => { ++request.current; }, []);
  useEffect(() => { if (value) void load(); }, [value, department, agent]);
  const create = async () => {
    if (!name?.trim() || busy) return;
    const id = ++request.current;
    setBusy(true);
    setFailed(false);
    try {
      const domain = await api.createDomain(department, agent, name.trim());
      if (id !== request.current) return;
      setName(null);
      setDomains(old => [...old, domain]);
      select.current(domain.domain_id);
    } catch {
      if (id === request.current) setFailed(true);
    } finally {
      if (id === request.current) setBusy(false);
    }
  };
  const label = he ? 'סביבת סוכן' : 'Agent domain';
  return <div style={{ marginBottom: 12 }}>
    <Typography.Text type="secondary">{label}</Typography.Text>
    <Space.Compact style={{ width: '100%' }}>
      <Select aria-label={label} style={{ width: '100%' }} allowClear value={value} loading={busy} disabled={name !== null}
        placeholder={he ? 'ללא שמירת גרסה' : 'No version tracking'}
        onOpenChange={open => { if (open && !busy) void load(); }}
        onChange={onChange} options={domains.map(d => ({
          value: d.domain_id, disabled: d.status !== 'ACTIVE' || d.quarantined_versions > 0,
          label: [d.name, 'v' + d.head_version, d.quarantined_versions ? (he ? 'בהסגר' : 'Quarantined') :
            d.status === 'FROZEN' ? (he ? 'מוקפאת' : 'Frozen') : d.writer_active ? (he ? 'בשימוש' : 'In use') : '']
            .filter(Boolean).join(' · '),
        }))} />
      {manager && <Button disabled={busy} onClick={() => setName(name === null ? '' : null)}>
        {name === null ? (he ? 'חדשה' : 'New') : (he ? 'ביטול' : 'Cancel')}
      </Button>}
    </Space.Compact>
    {name !== null && <Space.Compact style={{ width: '100%', marginTop: 6 }}>
      <Input maxLength={120} disabled={busy} value={name} placeholder={he ? 'שם הסביבה' : 'Domain name'}
        onChange={e => setName(e.target.value)} />
      <Button disabled={!name.trim()} loading={busy} onClick={() => void create()}>
        {he ? 'יצירה עכשיו' : 'Create now'}
      </Button>
    </Space.Compact>}
    {failed && <Typography.Text type="danger">{he ? 'הפעולה נכשלה. נסו שוב.' : 'Domain request failed. Try again.'}</Typography.Text>}
    {value && <Typography.Text type="secondary">{he ? 'בסיום מוצלח תישמר טביעת הפלט בלבד.' :
      'Successful steps record only an output digest.'}</Typography.Text>}
  </div>;
}
