import { Button, Checkbox, Input, InputNumber, Select, Space, Typography } from 'antd';
import { useWorkflowEvaluationText } from '../../i18n/workflowEvaluation';
import type { WorkflowEvaluationRubric } from '../../types/workflowSettings';

const identifier = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/;

export function evaluationStepKeys(definition: string) {
  try {
    const steps: unknown = JSON.parse(definition).steps;
    if (!Array.isArray(steps)) return [];
    return Array.from(new Set(steps.flatMap(step => {
      const key = step?.key ?? step?.id;
      return typeof key === 'string' && identifier.test(key) ? [key] : [];
    })));
  } catch {
    return [];
  }
}

export function validRubric(rubric: WorkflowEvaluationRubric | null, steps: string[]) {
  const percent = rubric?.automatic_sample_percent ?? 0;
  return rubric === null || (
    Number.isInteger(percent) && percent >= 0 && percent <= 100
    && rubric.output_steps.length > 0 && rubric.output_steps.every(key => steps.includes(key))
    && rubric.criteria.length > 0 && new Set(rubric.criteria.map(item => item.id)).size === rubric.criteria.length
    && rubric.criteria.every(item => identifier.test(item.id) && item.instruction.trim().length > 0
      && Number.isInteger(item.weight) && item.weight >= 1 && item.weight <= 100)
  );
}

export function WorkflowRubricFields({ value, stepKeys, onChange, disabled }: {
  value: WorkflowEvaluationRubric | null;
  stepKeys: string[];
  onChange: (rubric: WorkflowEvaluationRubric | null) => void;
  disabled: boolean;
}) {
  const text = useWorkflowEvaluationText();
  const update = (index: number, change: Partial<WorkflowEvaluationRubric['criteria'][number]>) => {
    if (!value) return;
    onChange({ ...value, criteria: value.criteria.map((item, current) =>
      current === index ? { ...item, ...change } : item) });
  };
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Checkbox checked={value !== null} disabled={disabled} onChange={event => onChange(event.target.checked
      ? { output_steps: [], criteria: [{ id: 'quality', instruction: '', weight: 1 }], automatic_sample_percent: 0 } : null)}>
      {text.enableRubric}
    </Checkbox>
    {value && <>
      <Typography.Text type="secondary">{text.dataScope}</Typography.Text>
      <Space wrap>
        <Typography.Text>{text.automaticSample}</Typography.Text>
        <InputNumber aria-label={text.automaticSample} min={0} max={100}
          value={value.automatic_sample_percent ?? 0} disabled={disabled}
          onChange={automatic_sample_percent => onChange({ ...value, automatic_sample_percent: automatic_sample_percent ?? 0 })} />
      </Space>
      <Typography.Text type="secondary">{text.automaticSampleHelp}</Typography.Text>
      <Select mode="multiple" maxCount={6} disabled={disabled} aria-label={text.outputSteps}
        placeholder={text.outputSteps} value={value.output_steps} style={{ width: '100%' }}
        options={stepKeys.map(key => ({ value: key, label: key }))}
        onChange={output_steps => onChange({ ...value, output_steps })} />
      {value.criteria.map((item, index) => <Space wrap key={index}>
        <Input value={item.id} placeholder={text.criterion} aria-label={text.criterion}
          maxLength={80} disabled={disabled} onChange={event => update(index, { id: event.target.value })} />
        <InputNumber controls min={1} max={100} value={item.weight} aria-label={text.weight}
          disabled={disabled} onChange={weight => update(index, { weight: weight ?? 0 })} />
        <Input.TextArea value={item.instruction} placeholder={text.instructions} aria-label={text.instructions}
          maxLength={500} disabled={disabled} onChange={event => update(index, { instruction: event.target.value })} />
        <Button disabled={disabled || value.criteria.length <= 1} onClick={() => onChange({
          ...value, criteria: value.criteria.filter((_, current) => current !== index),
        })}>{text.removeCriterion}</Button>
      </Space>)}
      <Button disabled={disabled || value.criteria.length >= 8} onClick={() => onChange({
        ...value, criteria: [...value.criteria, { id: '', instruction: '', weight: 1 }],
      })}>{text.addCriterion}</Button>
      {!validRubric(value, stepKeys) && <Typography.Text type="danger">{text.invalidRubric}</Typography.Text>}
    </>}
  </Space>;
}
