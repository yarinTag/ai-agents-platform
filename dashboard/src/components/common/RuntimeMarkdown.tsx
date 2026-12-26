import { memo, useId, useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import { isStructuredRuntimeOutput, runtimeMarkdownOptions } from './runtimeMarkdownOptions';
import './runtimeMarkdown.css';

export const RuntimeMarkdown = memo(function RuntimeMarkdown({ source, preserveStructuredOutput = false }: {
  source: string; preserveStructuredOutput?: boolean;
}) {
  const id = useId();
  const options = useMemo(() => runtimeMarkdownOptions(`runtime-${id}-`), [id]);
  return (
    <div className="runtime-markdown" dir="auto">
      {preserveStructuredOutput && isStructuredRuntimeOutput(source)
        ? <pre><code>{source}</code></pre>
        : <ReactMarkdown {...options}>{source}</ReactMarkdown>}
    </div>
  );
});
