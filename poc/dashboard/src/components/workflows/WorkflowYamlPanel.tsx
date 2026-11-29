import { Button, Input, Space, Typography } from 'antd';
import { CheckOutlined, CopyOutlined, DownloadOutlined } from '@ant-design/icons';
import type { useWorkflowBuilder } from './useWorkflowBuilder';

export function WorkflowYamlPanel({ model }: { model: ReturnType<typeof useWorkflowBuilder> }) {
  const { copied, yamlContent, yamlDirty, formatting, generating, saving } = model;
  const busy = formatting || generating || saving;

  return (
    <div>
      <Space wrap style={{ marginBlockEnd: 12 }}>
        <Button type="primary" disabled={!yamlDirty || !yamlContent.trim() || busy}
          loading={yamlDirty && formatting} onClick={model.handleSyncYamlToVisual}>
          Apply YAML
        </Button>
        <Button icon={copied ? <CheckOutlined /> : <CopyOutlined />} disabled={!yamlContent}
          onClick={model.handleCopyYaml}>
          {copied ? 'Copied' : 'Copy'}
        </Button>
        <Button icon={<DownloadOutlined />} disabled={!yamlContent} onClick={model.handleDownloadYaml}>
          Download YAML
        </Button>
      </Space>
      <Typography.Paragraph type="secondary">
        Edit the full workflow definition, then apply it to validate your changes before saving.
      </Typography.Paragraph>
      <Input.TextArea aria-label="Workflow YAML" dir="ltr" spellCheck={false}
        rows={20} readOnly={busy} value={yamlContent}
        onChange={event => model.handleYamlChange(event.target.value)}
        style={{ fontFamily: 'monospace', background: '#090d13', lineHeight: 1.5 }} />
    </div>
  );
}
