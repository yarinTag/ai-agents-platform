import React from 'react';
import { Card, Table, Tag, Empty, Space, Typography } from 'antd';
import { RegressionRevision } from '../../services/regressionApi';
import { useTranslation } from '../../i18n';

interface Props {
  suites: RegressionRevision[];
  loading: boolean;
}

export const RegressionSuitesTab: React.FC<Props> = ({ suites, loading }) => {
  const { t } = useTranslation();

  if (suites.length === 0 && !loading) {
    return (
      <Card size="small">
        <Empty description={t('regression.noSuites')} />
      </Card>
    );
  }

  return (
    <Card size="small" title={t('regression.suitesTitle')}>
      <Table<RegressionRevision>
        rowKey={(r) => `${r.object_id}:${r.revision}`}
        size="small"
        loading={loading}
        dataSource={suites}
        pagination={{ pageSize: 10 }}
        columns={[
          {
            title: t('regression.name'),
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <Typography.Text strong>{String(r.definition.name || r.object_id)}</Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                  {r.object_id}
                </Typography.Text>
              </Space>
            ),
          },
          {
            title: t('regression.revision'),
            dataIndex: 'revision',
            render: (rev: number) => <Tag color="blue">v{rev}</Tag>,
          },
          {
            title: t('regression.workflow'),
            render: (_, r) => (
              <code>
                {String(r.definition.workflow_id || '-')}@v{String(r.definition.workflow_revision || 1)}
              </code>
            ),
          },
          {
            title: t('regression.casesCount'),
            render: (_, r) => {
              const cases = Array.isArray(r.definition.cases) ? r.definition.cases : [];
              return <Tag>{cases.length}</Tag>;
            },
          },
          {
            title: t('regression.digest'),
            dataIndex: 'definition_sha256',
            render: (sha: string) => <code>{sha.slice(0, 12)}</code>,
          },
        ]}
      />
    </Card>
  );
};
