import { useState } from 'react';
import { Button, Input, Space, Typography } from 'antd';
import { useSharedWorkspaceText } from '../../i18n/sharedWorkspace';

export function SharedVerifierCommand({ value, onApply }: {
  value?: string[];
  onApply: (command?: string[]) => void;
}) {
  const text = useSharedWorkspaceText();
  const current = value ? JSON.stringify(value) : '';
  const [draft, setDraft] = useState(current);
  const [invalid, setInvalid] = useState(false);

  const apply = () => {
    if (!draft.trim()) {
      onApply();
      return;
    }
    try {
      const argv: unknown = JSON.parse(draft);
      if (!Array.isArray(argv) || argv.length < 1 || argv.length > 64
        || typeof argv[0] !== 'string' || !argv[0].trim()
        || argv.some(part => typeof part !== 'string' || part.includes('\0') || Array.from(part).length > 2048)) {
        setInvalid(true);
        return;
      }
      onApply(argv);
    } catch {
      setInvalid(true);
    }
  };

  return <Space direction="vertical">
    <Input aria-label={text.command} dir="ltr" placeholder='["python", "-m", "pytest"]'
      value={draft} status={invalid ? 'error' : undefined}
      onChange={event => { setDraft(event.target.value); setInvalid(false); }} />
    <Button size="small" disabled={draft === current || invalid} onClick={apply}>{text.applyCommand}</Button>
    {invalid && <Typography.Text type="danger" role="alert">{text.invalidCommand}</Typography.Text>}
  </Space>;
}
