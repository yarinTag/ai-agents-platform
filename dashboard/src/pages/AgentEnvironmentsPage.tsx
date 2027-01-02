import React, { useCallback, useEffect, useState } from 'react';
import { Card, Tabs, Table, Tag, Button, Space, Alert, Drawer, Empty, Typography, message } from 'antd';
import { CloudServerOutlined, ReloadOutlined, LockOutlined, UnlockOutlined, WarningOutlined } from '@ant-design/icons';
import { useAuth } from '../context/AuthContext';
import { usePermissions } from '../hooks/usePermissions';
import { useTranslation } from '../i18n';
import {
  agentEnvironmentsApi,
  AgentDomainSummary,
  AgentDomainVersion,
  MachineProfileSummary,
} from '../services/agentEnvironmentsApi';

const AgentEnvironmentsPage: React.FC = () => {
  const { t } = useTranslation();
  const { activeDepartmentId, user } = useAuth();
  const permissions = usePermissions();

  const [profiles, setProfiles] = useState<MachineProfileSummary[]>([]);
  const [profilesConfigured, setProfilesConfigured] = useState(false);
  const [domains, setDomains] = useState<AgentDomainSummary[]>([]);
  const [selectedDomain, setSelectedDomain] = useState<AgentDomainSummary | null>(null);
  const [versions, setVersions] = useState<AgentDomainVersion[]>([]);
  const [loading, setLoading] = useState(false);

  const loadAll = useCallback(async () => {
    if (!activeDepartmentId) return;
    setLoading(true);
    try {
      const [p, d] = await Promise.all([
        agentEnvironmentsApi.getProfiles(),
        agentEnvironmentsApi.listDomains(activeDepartmentId),
      ]);
      setProfiles(p.profiles);
      setProfilesConfigured(p.configured);
      setDomains(d);
    } catch {
      setDomains([]);
    } finally {
      setLoading(false);
    }
  }, [activeDepartmentId]);

  useEffect(() => {
    setSelectedDomain(null);
    setVersions([]);
    void loadAll();
  }, [activeDepartmentId, user?.id, loadAll]);

  const inspectDomain = async (domain: AgentDomainSummary) => {
    if (!activeDepartmentId) return;
    setSelectedDomain(domain);
    const list = await agentEnvironmentsApi.listVersions(activeDepartmentId, domain.domain_id).catch(() => []);
    setVersions(list);
  };

  const toggleFreeze = async (domain: AgentDomainSummary) => {
    if (!activeDepartmentId) return;
    try {
      await agentEnvironmentsApi.setFrozen(activeDepartmentId, domain.domain_id, domain.status === 'ACTIVE');
      message.success(t('environments.statusUpdated', undefined, 'Domain status updated'));
      void loadAll();
    } catch {
      message.error(t('environments.actionFailed', undefined, 'Action failed'));
    }
  };

  const handleQuarantine = async (ver: AgentDomainVersion) => {
    if (!activeDepartmentId || !selectedDomain) return;
    try {
      await agentEnvironmentsApi.quarantineVersion(activeDepartmentId, selectedDomain.domain_id, ver.version, 'Quarantined via console');
      message.success(t('environments.quarantined', undefined, 'Version quarantined'));
      void inspectDomain(selectedDomain);
      void loadAll();
    } catch {
      message.error(t('environments.actionFailed', undefined, 'Action failed'));
    }
  };

  if (!activeDepartmentId) {
    return <Alert type="info" showIcon message={t('environments.selectDepartment', undefined, 'Select a department to view agent environments.')} />;
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <Space>
          <CloudServerOutlined style={{ fontSize: 22, color: '#38bdf8' }} />
          <div>
            <Typography.Title level={4} style={{ margin: 0 }}>
              {t('environments.title', undefined, 'Agent Environments & Continuity')}
            </Typography.Title>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {t('environments.subtitle', undefined, 'Isolated Runner machine profiles, single-writer agent domains, artifact versions and quarantine')}
            </Typography.Text>
          </div>
        </Space>
        <Button icon={<ReloadOutlined />} onClick={() => void loadAll()} loading={loading}>
          {t('environments.refresh', undefined, 'Refresh')}
        </Button>
      </div>

      <Tabs
        defaultActiveKey="domains"
        items={[
          {
            key: 'domains',
            label: t('environments.tabDomains', undefined, 'Agent Domains'),
            children: (
              <Card size="small">
                {domains.length === 0 && !loading ? (
                  <Empty description={t('environments.noDomains', undefined, 'No persistent agent domains in this department')} />
                ) : (
                  <Table<AgentDomainSummary>
                    rowKey="domain_id"
                    size="small"
                    loading={loading}
                    dataSource={domains}
                    pagination={false}
                    columns={[
                      { title: t('environments.name', undefined, 'Domain'), dataIndex: 'name' },
                      { title: t('environments.agent', undefined, 'Agent'), dataIndex: 'agent_id', render: (a: string) => <code>{a}</code> },
                      { title: 'Head', dataIndex: 'head_version', render: (v: number) => <Tag color="blue">v{v}</Tag> },
                      { title: t('environments.writer', undefined, 'Writer'), dataIndex: 'writer_active',
                        render: (active: boolean, domain) => active
                          ? <Tag color="processing">{t('environments.inUse', undefined, 'In use')} · #{domain.writer_epoch}</Tag>
                          : '—' },
                      {
                        title: t('environments.status', undefined, 'Status'),
                        dataIndex: 'status',
                        render: (st: string) => <Tag color={st === 'ACTIVE' ? 'success' : 'warning'}>{st}</Tag>,
                      },
                      {
                        title: t('environments.quarantinedCount', undefined, 'Quarantined'),
                        dataIndex: 'quarantined_versions',
                        render: (n: number) => (n > 0 ? <Tag color="error">{n}</Tag> : <Tag>0</Tag>),
                      },
                      {
                        title: t('environments.actions', undefined, 'Actions'),
                        render: (_, d) => (
                          <Space>
                            <Button size="small" onClick={() => void inspectDomain(d)}>
                              {t('environments.versions', undefined, 'Versions')}
                            </Button>
                            {permissions.rank >= 3 && (
                              <Button
                                size="small"
                                icon={d.status === 'ACTIVE' ? <LockOutlined /> : <UnlockOutlined />}
                                onClick={() => void toggleFreeze(d)}
                              >
                                {d.status === 'ACTIVE' ? t('environments.freeze', undefined, 'Freeze') : t('environments.unfreeze', undefined, 'Unfreeze')}
                              </Button>
                            )}
                          </Space>
                        ),
                      },
                    ]}
                  />
                )}
              </Card>
            ),
          },
          {
            key: 'profiles',
            label: t('environments.tabProfiles', undefined, 'Machine Profiles'),
            children: (
              <Space direction="vertical" size="small" style={{ width: '100%' }}>
                {!profilesConfigured && (
                  <Alert
                    type="info"
                    showIcon
                    message={t('environments.profilesUnconfigured', undefined, 'Runner machine profiles are currently opt-in and unconfigured on this host.')}
                  />
                )}
                <Card size="small">
                  <Table<MachineProfileSummary>
                    rowKey="name"
                    size="small"
                    dataSource={profiles}
                    pagination={false}
                    columns={[
                      { title: t('environments.profile', undefined, 'Profile'), dataIndex: 'name', render: (n: string) => <Tag color="purple">{n}</Tag> },
                      { title: 'CPU', dataIndex: 'cpu' },
                      { title: 'Memory', dataIndex: 'memory' },
                      {
                        title: t('environments.status', undefined, 'Status'),
                        dataIndex: 'status',
                        render: (st: string) => <Tag color={st === 'PINNED' ? 'success' : 'default'}>{st}</Tag>,
                      },
                    ]}
                  />
                </Card>
              </Space>
            ),
          },
        ]}
      />

      <Drawer
        width={680}
        open={Boolean(selectedDomain)}
        onClose={() => setSelectedDomain(null)}
        title={selectedDomain ? `${selectedDomain.name} — ${t('environments.versions', undefined, 'Versions')}` : ''}
      >
        <Table<AgentDomainVersion>
          rowKey="version"
          size="small"
          dataSource={versions}
          pagination={false}
          columns={[
            { title: 'Version', dataIndex: 'version', render: (v: number) => <Tag color="blue">v{v}</Tag> },
            { title: 'Attempt', dataIndex: 'attempt_id', render: (a: string) => <code>{a.slice(0, 12)}</code> },
            { title: 'Manifest SHA', dataIndex: 'manifest_sha256', render: (s: string) => <code>{s.slice(0, 12)}</code> },
            {
              title: t('environments.status', undefined, 'Status'),
              render: (_, v) =>
                v.quarantined ? (
                  <Tag color="error" icon={<WarningOutlined />}>QUARANTINED</Tag>
                ) : (
                  <Tag color="success">PROMOTED</Tag>
                ),
            },
            {
              title: t('environments.actions', undefined, 'Actions'),
              render: (_, v) =>
                permissions.rank >= 3 && !v.quarantined ? (
                  <Button size="small" danger onClick={() => void handleQuarantine(v)}>
                    {t('environments.quarantine', undefined, 'Quarantine')}
                  </Button>
                ) : null,
            },
          ]}
        />
      </Drawer>
    </Space>
  );
};

export default AgentEnvironmentsPage;
