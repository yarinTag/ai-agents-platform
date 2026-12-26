import React from 'react';
import { Card, Table, Tag, Empty, Space } from 'antd';
import { RegressionRevision } from '../../services/regressionApi';
import { useTranslation } from '../../i18n';

interface GovernanceProps {
  environments: RegressionRevision[];
  datasets: RegressionRevision[];
  mappings: RegressionRevision[];
  loading: boolean;
}

export const RegressionBenchmarksTab: React.FC<{ datasets: RegressionRevision[]; loading: boolean }> = ({
  datasets,
  loading,
}) => {
  const { t } = useTranslation();
  if (datasets.length === 0 && !loading) {
    return (
      <Card size="small">
        <Empty description={t('regression.noDatasets')} />
      </Card>
    );
  }
  return (
    <Card size="small" title={t('regression.benchmarksTitle')}>
      <Table<RegressionRevision>
        rowKey={(r) => `${r.object_id}:${r.revision}`}
        size="small"
        loading={loading}
        dataSource={datasets}
        columns={[
          { title: t('regression.name'), render: (_, r) => String(r.definition.name || r.object_id) },
          { title: t('regression.revision'), dataIndex: 'revision', render: (v: number) => <Tag color="purple">v{v}</Tag> },
          {
            title: t('regression.itemsCount'),
            render: (_, r) => (Array.isArray(r.definition.items) ? r.definition.items.length : 0),
          },
          {
            title: 'Rubric SHA',
            render: (_, r) => <code>{String(r.definition.rubric_sha256 || '').slice(0, 12)}</code>,
          },
        ]}
      />
    </Card>
  );
};

export const RegressionAdminTab: React.FC<GovernanceProps> = ({ environments, mappings, loading }) => {
  const { t } = useTranslation();
  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card size="small" title={t('regression.environmentsTitle')}>
        {environments.length === 0 && !loading ? (
          <Empty description={t('regression.noEnvironments')} />
        ) : (
          <Table<RegressionRevision>
            rowKey={(r) => `${r.object_id}:${r.revision}`}
            size="small"
            loading={loading}
            dataSource={environments}
            pagination={false}
            columns={[
              { title: t('regression.name'), render: (_, r) => String(r.definition.name || r.object_id) },
              { title: t('regression.profile'), render: (_, r) => <Tag>{String(r.definition.profile || '-')}</Tag> },
              { title: t('regression.network'), render: (_, r) => <Tag color="green">{String(r.definition.network || 'none')}</Tag> },
              { title: t('regression.revision'), dataIndex: 'revision', render: (v: number) => <Tag>v{v}</Tag> },
            ]}
          />
        )}
      </Card>

      <Card size="small" title={t('regression.impactMappingsTitle')}>
        {mappings.length === 0 && !loading ? (
          <Empty description={t('regression.noMappings')} />
        ) : (
          <Table<RegressionRevision>
            rowKey={(r) => `${r.object_id}:${r.revision}`}
            size="small"
            loading={loading}
            dataSource={mappings}
            pagination={false}
            columns={[
              { title: t('regression.name'), render: (_, r) => String(r.definition.name || r.object_id) },
              { title: t('regression.repository'), render: (_, r) => <code>{String(r.definition.repository || '-')}</code> },
              {
                title: t('regression.rulesCount'),
                render: (_, r) => (Array.isArray(r.definition.rules) ? r.definition.rules.length : 0),
              },
              { title: t('regression.revision'), dataIndex: 'revision', render: (v: number) => <Tag>v{v}</Tag> },
            ]}
          />
        )}
      </Card>
    </Space>
  );
};
