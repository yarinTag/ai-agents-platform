import React, { useCallback, useEffect, useState } from 'react';
import { Tabs, Alert, Button, Space, Typography } from 'antd';
import { ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { useAuth } from '../context/AuthContext';
import { usePermissions } from '../hooks/usePermissions';
import { useTranslation } from '../i18n';
import { regressionApi, RegressionRevision, RegressionRun } from '../services/regressionApi';
import { RegressionOverviewTab } from './regression/RegressionOverviewTab';
import { RegressionSuitesTab } from './regression/RegressionSuitesTab';
import { RegressionRunDetailDrawer } from './regression/RegressionRunDetailDrawer';
import { RegressionBenchmarksTab, RegressionAdminTab } from './regression/RegressionGovernanceTabs';

const RegressionHub: React.FC = () => {
  const { t } = useTranslation();
  const { activeDepartmentId, user } = useAuth();
  const permissions = usePermissions();

  const [suites, setSuites] = useState<RegressionRevision[]>([]);
  const [environments, setEnvironments] = useState<RegressionRevision[]>([]);
  const [datasets, setDatasets] = useState<RegressionRevision[]>([]);
  const [mappings, setMappings] = useState<RegressionRevision[]>([]);
  const [runs, setRuns] = useState<RegressionRun[]>([]);
  const [selectedRun, setSelectedRun] = useState<RegressionRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [unavailable, setUnavailable] = useState(false);

  const loadAll = useCallback(async () => {
    if (!activeDepartmentId) return;
    setLoading(true);
    setUnavailable(false);
    try {
      const [s, e, d, m, r] = await Promise.all([
        regressionApi.listSuites(activeDepartmentId),
        regressionApi.listEnvironments(activeDepartmentId),
        regressionApi.listDatasets(activeDepartmentId),
        regressionApi.listImpactMappings(activeDepartmentId),
        regressionApi.listRuns(activeDepartmentId),
      ]);
      setSuites(s);
      setEnvironments(e);
      setDatasets(d);
      setMappings(m);
      setRuns(r);
    } catch (err: unknown) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 503) setUnavailable(true);
    } finally {
      setLoading(false);
    }
  }, [activeDepartmentId]);

  useEffect(() => {
    setSelectedRun(null);
    void loadAll();
  }, [activeDepartmentId, user?.id, loadAll]);

  if (!activeDepartmentId) {
    return <Alert type="info" showIcon message={t('regression.selectDepartment')} />;
  }

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
        <Space>
          <SafetyCertificateOutlined style={{ fontSize: 22, color: '#10b981' }} />
          <div>
            <Typography.Title level={4} style={{ margin: 0 }}>
              {t('regression.title')}
            </Typography.Title>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {t('regression.subtitle')}
            </Typography.Text>
          </div>
        </Space>
        <Button icon={<ReloadOutlined />} onClick={() => void loadAll()} loading={loading}>
          {t('regression.refresh')}
        </Button>
      </div>

      {unavailable && <Alert type="warning" showIcon message={t('regression.schemaUnavailable')} />}

      <Tabs
        defaultActiveKey="overview"
        items={[
          {
            key: 'overview',
            label: t('regression.tabOverview'),
            children: <RegressionOverviewTab runs={runs} loading={loading} onSelectRun={setSelectedRun} />,
          },
          {
            key: 'suites',
            label: t('regression.tabSuites'),
            children: <RegressionSuitesTab suites={suites} loading={loading} />,
          },
          {
            key: 'benchmarks',
            label: t('regression.tabBenchmarks'),
            children: <RegressionBenchmarksTab datasets={datasets} loading={loading} />,
          },
          {
            key: 'admin',
            label: t('regression.tabAdmin'),
            children: (
              <RegressionAdminTab
                environments={environments}
                datasets={datasets}
                mappings={mappings}
                loading={loading}
              />
            ),
          },
        ]}
      />

      <RegressionRunDetailDrawer
        departmentId={activeDepartmentId}
        run={selectedRun}
        canOperate={permissions.rank >= 2}
        onClose={() => setSelectedRun(null)}
        onRefresh={() => void loadAll()}
      />
    </Space>
  );
};

export default RegressionHub;
