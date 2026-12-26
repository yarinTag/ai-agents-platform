import React, { useEffect, useState } from 'react';
import { Drawer, Descriptions, Tag, Table, Space, Button, Alert, Divider, message } from 'antd';
import { StopOutlined, RedoOutlined, BugOutlined } from '@ant-design/icons';
import {
  regressionApi,
  RegressionCaseRun,
  RegressionRun,
  RegressionTriageItem,
} from '../../services/regressionApi';
import { verdictColor } from './RegressionOverviewTab';
import { useTranslation } from '../../i18n';

interface Props {
  departmentId: string;
  run: RegressionRun | null;
  canOperate: boolean;
  onClose: () => void;
  onRefresh: () => void;
}

export const RegressionRunDetailDrawer: React.FC<Props> = ({
  departmentId,
  run,
  canOperate,
  onClose,
  onRefresh,
}) => {
  const { t } = useTranslation();
  const [cases, setCases] = useState<RegressionCaseRun[]>([]);
  const [gate, setGate] = useState<Record<string, unknown> | null>(null);
  const [triage, setTriage] = useState<RegressionTriageItem[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!run || !departmentId) return;
    let cancelled = false;
    setLoading(true);
    Promise.all([
      regressionApi.listRunCases(departmentId, run.run_id).catch(() => []),
      regressionApi.getQualityGate(departmentId, run.run_id).catch(() => null),
      regressionApi.listTriage(departmentId, run.run_id).catch(() => []),
    ]).then(([c, g, tr]) => {
      if (cancelled) return;
      setCases(c);
      setGate(g);
      setTriage(tr);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [departmentId, run?.run_id]);

  const handleCancel = async () => {
    if (!run) return;
    try {
      await regressionApi.cancelRun(departmentId, run.run_id);
      message.success(t('regression.cancelRequested'));
      onRefresh();
    } catch {
      message.error(t('regression.actionFailed'));
    }
  };

  const handleRerun = async () => {
    if (!run) return;
    try {
      await regressionApi.rerun(departmentId, run.run_id, `rerun-${Date.now()}`);
      message.success(t('regression.rerunAdmitted'));
      onRefresh();
    } catch {
      message.error(t('regression.actionFailed'));
    }
  };

  const handleTriage = async (caseKey: string) => {
    if (!run) return;
    try {
      await regressionApi.requestTriage(departmentId, run.run_id, {
        case_key: caseKey,
        role: 'failure_analyzer',
        max_cycles: 2,
        budget_cap_usd: 1.0,
      });
      message.success(t('regression.triageRequested'));
      const updated = await regressionApi.listTriage(departmentId, run.run_id).catch(() => []);
      setTriage(updated);
    } catch {
      message.error(t('regression.actionFailed'));
    }
  };

  return (
    <Drawer
      width={720}
      open={Boolean(run)}
      onClose={onClose}
      title={run ? `${t('regression.runDetails')} — ${run.run_id.slice(0, 12)}` : ''}
      extra={
        run && canOperate ? (
          <Space>
            <Button size="small" danger icon={<StopOutlined />} onClick={handleCancel}>
              {t('regression.cancel')}
            </Button>
            <Button size="small" icon={<RedoOutlined />} onClick={handleRerun}>
              {t('regression.rerun')}
            </Button>
          </Space>
        ) : null
      }
    >
      {run && (
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          {run.blocked_reason && <Alert type="warning" showIcon message={run.blocked_reason} />}

          <Descriptions bordered size="small" column={2}>
            <Descriptions.Item label={t('regression.status')}>
              <Tag>{run.status}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label={t('regression.verdict')}>
              <Tag color={verdictColor(run.verdict)}>{run.verdict || 'PENDING'}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label={t('regression.commit')}>
              <code>{run.target_commit.slice(0, 12)}</code>
            </Descriptions.Item>
            <Descriptions.Item label={t('regression.trigger')}>{run.trigger_type}</Descriptions.Item>
            <Descriptions.Item label="Plan SHA" span={2}>
              <code>{run.plan_sha256}</code>
            </Descriptions.Item>
          </Descriptions>

          {gate && (
            <Alert
              type={gate.verdict === 'PASS' ? 'success' : gate.verdict === 'FAIL' ? 'error' : 'warning'}
              message={`${t('regression.qualityGate')}: ${String(gate.verdict)}`}
              description={`decision_sha256: ${String(gate.decision_sha256 || '').slice(0, 16)}`}
            />
          )}

          <Divider>{t('regression.casesTitle')}</Divider>
          <Table<RegressionCaseRun>
            rowKey="case_run_id"
            size="small"
            loading={loading}
            dataSource={cases}
            pagination={false}
            columns={[
              { title: t('regression.caseKey'), dataIndex: 'case_key' },
              { title: t('regression.adapter'), dataIndex: 'adapter', render: (a: string) => <Tag>{a}</Tag> },
              { title: t('regression.attempts'), dataIndex: 'attempt_count' },
              {
                title: t('regression.verdict'),
                dataIndex: 'final_verdict',
                render: (v: string | null) => <Tag color={verdictColor(v)}>{v || 'PENDING'}</Tag>,
              },
              {
                title: t('regression.actions'),
                render: (_, c) =>
                  canOperate && c.final_verdict && c.final_verdict !== 'PASSED' ? (
                    <Button size="small" icon={<BugOutlined />} onClick={() => handleTriage(c.case_key)}>
                      {t('regression.triage')}
                    </Button>
                  ) : null,
              },
            ]}
          />

          {triage.length > 0 && (
            <>
              <Divider>{t('regression.triageTitle')}</Divider>
              <Table<RegressionTriageItem>
                rowKey="triage_id"
                size="small"
                dataSource={triage}
                pagination={false}
                columns={[
                  { title: t('regression.caseKey'), dataIndex: 'case_key' },
                  { title: t('regression.role'), dataIndex: 'role', render: (r: string) => <Tag>{r}</Tag> },
                  { title: t('regression.status'), dataIndex: 'status', render: (s: string) => <Tag>{s}</Tag> },
                  {
                    title: 'Fingerprint',
                    dataIndex: 'fingerprint_sha256',
                    render: (fp: string) => <code>{fp.slice(0, 10)}</code>,
                  },
                ]}
              />
            </>
          )}
        </Space>
      )}
    </Drawer>
  );
};
