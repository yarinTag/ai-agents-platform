import React from 'react';
import { Card, Col, Row, Statistic, Table, Tag, Button, Space, Empty } from 'antd';
import { CheckCircleOutlined, CloseCircleOutlined, WarningOutlined, SyncOutlined, EyeOutlined } from '@ant-design/icons';
import { RegressionRun } from '../../services/regressionApi';
import { useTranslation } from '../../i18n';

interface Props {
  runs: RegressionRun[];
  loading: boolean;
  onSelectRun: (run: RegressionRun) => void;
}

export const verdictColor = (verdict: string | null) => {
  switch (verdict) {
    case 'PASS':
    case 'PASSED':
      return 'success';
    case 'FAIL':
    case 'FAILED':
    case 'ERROR':
      return 'error';
    case 'BLOCKED':
      return 'warning';
    default:
      return 'default';
  }
};

export const RegressionOverviewTab: React.FC<Props> = ({ runs, loading, onSelectRun }) => {
  const { t } = useTranslation();
  const completed = runs.filter((r) => r.status === 'COMPLETED');
  const passed = completed.filter((r) => r.verdict === 'PASS').length;
  const passRate = completed.length > 0 ? Math.round((passed / completed.length) * 100) : 0;
  const pendingRecovery = runs.filter((r) => r.status === 'RECOVERY_REQUIRED').length;
  const failed = runs.filter((r) => r.verdict === 'FAIL' || r.verdict === 'ERROR').length;

  return (
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} md={6}>
          <Card size="small">
            <Statistic title={t('regression.passRate')} value={passRate} suffix="%" prefix={<CheckCircleOutlined style={{ color: '#10b981' }} />} />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small">
            <Statistic title={t('regression.totalRuns')} value={runs.length} prefix={<SyncOutlined style={{ color: '#38bdf8' }} />} />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small">
            <Statistic title={t('regression.regressions')} value={failed} prefix={<CloseCircleOutlined style={{ color: '#f87171' }} />} />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small">
            <Statistic title={t('regression.pendingRecovery')} value={pendingRecovery} prefix={<WarningOutlined style={{ color: '#f59e0b' }} />} />
          </Card>
        </Col>
      </Row>

      <Card size="small" title={t('regression.recentRuns')}>
        {runs.length === 0 && !loading ? (
          <Empty description={t('regression.noRuns')} />
        ) : (
          <Table<RegressionRun>
            rowKey="run_id"
            size="small"
            loading={loading}
            dataSource={runs}
            pagination={{ pageSize: 10 }}
            columns={[
              {
                title: t('regression.runId'),
                dataIndex: 'run_id',
                render: (id: string) => <code>{id.slice(0, 12)}</code>,
              },
              {
                title: t('regression.suite'),
                render: (_, r) => (
                  <span>
                    <code>{r.suite_id.slice(0, 10)}</code> <Tag>v{r.suite_revision}</Tag>
                  </span>
                ),
              },
              {
                title: t('regression.commit'),
                dataIndex: 'target_commit',
                render: (sha: string) => <code>{sha.slice(0, 8)}</code>,
              },
              {
                title: t('regression.status'),
                dataIndex: 'status',
                render: (status: string) => <Tag color={status === 'RECOVERY_REQUIRED' ? 'warning' : 'processing'}>{status}</Tag>,
              },
              {
                title: t('regression.verdict'),
                dataIndex: 'verdict',
                render: (v: string | null) => <Tag color={verdictColor(v)}>{v || 'PENDING'}</Tag>,
              },
              {
                title: t('regression.trigger'),
                dataIndex: 'trigger_type',
                render: (tr: string) => <Tag>{tr}</Tag>,
              },
              {
                title: t('regression.actions'),
                render: (_, r) => (
                  <Button size="small" icon={<EyeOutlined />} onClick={() => onSelectRun(r)}>
                    {t('regression.inspect')}
                  </Button>
                ),
              },
            ]}
          />
        )}
      </Card>
    </Space>
  );
};
