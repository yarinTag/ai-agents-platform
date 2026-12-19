import { useCallback, useEffect, useState } from 'react';
import { Alert, Button, Flex, Tag, Typography } from 'antd';
import { useRequestGeneration } from '../../hooks/useRequestGeneration';
import { useTranslation } from '../../i18n/I18nContext';
import { formatWorkflowSettingsText as fill, useWorkflowSettingsText } from '../../i18n/workflowSettings';
import { getWorkflowSchedule, setWorkflowSchedule } from '../../services/workflowSettingsApi';
import type { WorkflowSchedule } from '../../types/workflowSettings';
import { describeApiFailure } from './workflowSettingsRules';

interface Props {
  workflowId: string;
  revision: number;
  canManage: boolean;
}

export function WorkflowSchedulePanel({ workflowId, revision, canManage }: Props) {
  const { locale } = useTranslation();
  const text = useWorkflowSettingsText();
  const { begin, invalidate } = useRequestGeneration();
  const [schedule, setSchedule] = useState<WorkflowSchedule | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<'load' | 'save' | 'conflict' | null>(null);

  const load = useCallback(async () => {
    const current = begin();
    setBusy(true);
    setProblem(null);
    try {
      const response = await getWorkflowSchedule(workflowId);
      if (current()) setSchedule(response.data);
    } catch {
      if (current()) setProblem('load');
    } finally {
      if (current()) setBusy(false);
    }
  }, [begin, workflowId]);

  useEffect(() => {
    void load();
    return invalidate;
  }, [load, invalidate, revision]);

  const save = async (enabled: boolean) => {
    if (!schedule || busy || problem === 'conflict') return;
    const current = begin();
    setBusy(true);
    setProblem(null);
    try {
      const response = await setWorkflowSchedule(workflowId, enabled, schedule.revision);
      if (current()) setSchedule(response.data);
    } catch (error) {
      if (current()) setProblem(describeApiFailure(error).status === 409 ? 'conflict' : 'save');
    } finally {
      if (current()) setBusy(false);
    }
  };

  if (!schedule?.cron_expression && !problem) return null;

  const formatTime = (value: string) => new Intl.DateTimeFormat(locale, {
    dateStyle: 'medium', timeStyle: 'short', timeZone: 'UTC',
  }).format(new Date(value));

  return (
    <Flex vertical gap="small" style={{ marginBlockStart: 24 }}>
      <Typography.Title level={5} style={{ margin: 0 }}>{text.scheduleSection}</Typography.Title>
      {problem && (
        <Alert type="error" showIcon
          message={problem === 'load' ? text.scheduleLoadFailed : problem === 'conflict' ? text.scheduleChanged : text.scheduleSaveFailed}
          action={<Button size="small" loading={busy} onClick={() => void load()}>{text.reload}</Button>} />
      )}
      {schedule?.cron_expression && <>
        <Flex wrap="wrap" align="center" gap="small">
          <Typography.Text code dir="ltr">{schedule.cron_expression}</Typography.Text>
          <Tag color={schedule.enabled ? 'success' : undefined}>{schedule.enabled ? text.scheduleEnabled : text.scheduleDisabled}</Tag>
          {schedule.last_status && <Tag>{text.scheduleStatus[schedule.last_status]}</Tag>}
        </Flex>
        {schedule.next_run_at && <Typography.Text>{fill(text.scheduleNext, { time: formatTime(schedule.next_run_at) })}</Typography.Text>}
        {!schedule.eligible && <Typography.Text type="secondary">{text.scheduleIneligible}</Typography.Text>}
        {canManage && (schedule.eligible || schedule.enabled) && (
          <Flex wrap="wrap" gap="small">
            <Button disabled={busy || problem === 'conflict'} onClick={() => void save(!schedule.enabled)}>
              {schedule.enabled ? text.scheduleDisable : text.scheduleEnable}
            </Button>
            {schedule.enabled && schedule.last_status === 'BLOCKED' && (
              <Button disabled={busy || problem === 'conflict'} onClick={() => void save(true)}>{text.scheduleRebind}</Button>
            )}
          </Flex>
        )}
      </>}
    </Flex>
  );
}
