import { Tag } from 'antd';
import { useWorkflowRunText } from '../../i18n/workflowRun';

interface DiffLine {
  value: string;
  before?: number;
  after?: number;
  kind?: 'added' | 'removed';
}

function diffLines(patch: string): DiffLine[] {
  let before: number | undefined;
  let after: number | undefined;
  return patch.replace(/\n$/, '').split('\n').map(value => {
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(value);
    if (hunk) {
      before = Number(hunk[1]);
      after = Number(hunk[2]);
      return { value };
    }
    if (before === undefined || after === undefined) return { value };
    if (value.startsWith('+')) return { value, after: after++, kind: 'added' };
    if (value.startsWith('-')) return { value, before: before++, kind: 'removed' };
    if (value.startsWith(' ')) return { value, before: before++, after: after++ };
    return { value };
  });
}

export function UnifiedDiffView({ value }: { value: unknown }) {
  const copy = useWorkflowRunText();
  if (!value || typeof value !== 'object') return null;
  const diff = value as Record<string, unknown>;
  if (typeof diff.path !== 'string' || typeof diff.patch !== 'string'
      || typeof diff.added_lines !== 'number' || typeof diff.removed_lines !== 'number') return null;

  return (
    <details style={{ marginBlock: 4 }}>
      <summary style={{ cursor: 'pointer', overflowWrap: 'anywhere' }}>
        {copy.toolDiff} · <bdi>{diff.path}</bdi>{' '}
        <Tag color="success">+{diff.added_lines}</Tag>
        <Tag color="error">−{diff.removed_lines}</Tag>
      </summary>
      {diff.truncated === true && <div>{copy.toolDiffTruncated}</div>}
      <div dir="ltr" style={{ maxHeight: 320, overflow: 'auto', fontFamily: 'monospace', fontSize: 12 }}>
        {diffLines(diff.patch).map((line, index) => (
          <div key={index} style={{
            display: 'grid', gridTemplateColumns: '4ch 4ch minmax(max-content, 1fr)',
            minWidth: 'max-content', columnGap: 8,
            background: line.kind === 'added' ? 'rgba(46,160,67,.18)'
              : line.kind === 'removed' ? 'rgba(248,81,73,.18)' : undefined,
          }}>
            <span aria-hidden="true" style={{ opacity: .7, textAlign: 'end' }}>{line.before}</span>
            <span aria-hidden="true" style={{ opacity: .7, textAlign: 'end' }}>{line.after}</span>
            <span style={{ whiteSpace: 'pre' }}>{line.value}</span>
          </div>
        ))}
      </div>
    </details>
  );
}
