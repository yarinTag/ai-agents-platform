import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ReactMarkdown from 'react-markdown';
import { isStructuredRuntimeOutput, runtimeMarkdownOptions } from '../src/components/common/runtimeMarkdownOptions.ts';

const render = (source, prefix = 'trace-test-') =>
  renderToStaticMarkup(createElement(ReactMarkdown, runtimeMarkdownOptions(prefix), source));

test('renders GFM headings, tables, task lists, code and RTL text', () => {
  const html = render([
    '## בדיקה', '', '| Tool | State |', '| --- | --- |', '| Read | Complete |', '',
    '- [x] Reviewed', '', '```python', 'print("hello")', '```',
  ].join('\n'));
  assert.match(html, /<h2>בדיקה<\/h2>/);
  assert.match(html, /<th>Tool<\/th>.*<td>Read<\/td>/s);
  assert.match(html, /<input type="checkbox" disabled="" checked=""/);
  assert.match(html, /<pre><code class="language-python">print\(/);
});

test('raw HTML and external images cannot execute or load', () => {
  const html = render([
    '<iframe src="https://external.invalid"></iframe>', '',
    '<img src="https://external.invalid/raw.png" onerror="alert(1)">', '',
    '![Diagnostic image](https://external.invalid/chart.png)', '',
    '[unsafe](javascript:alert%281%29) [relative](/api/internal)',
    '[credentialed](https://alice:password@example.test/) [protocol-relative](//example.test/)',
    '[report](https://example.test/report?q=ok)',
  ].join('\n'));
  assert.doesNotMatch(html, /iframe|<img|onerror|external\.invalid|javascript:|\/api\/internal|password/);
  assert.match(html, /<span>Diagnostic image<\/span>/);
  assert.match(html, /href="https:\/\/example\.test\/report\?q=ok" target="_blank" rel="noopener noreferrer"/);
  assert.equal((html.match(/<a /g) || []).length, 1);
});

test('footnote anchors belong to the rendered trace', () => {
  const source = 'Evidence[^note]\n\n[^note]: An explanation.';
  const first = render(source, 'trace-one-');
  const second = render(source, 'trace-two-');
  assert.match(first, /href="#trace-one-fn-note"/);
  assert.match(first, /id="trace-one-fn-note"/);
  assert.match(first, /id="trace-one-footnote-label"/);
  assert.match(first, /aria-describedby="trace-one-footnote-label"/);
  assert.match(second, /href="#trace-two-fn-note"/);
  assert.doesNotMatch(second, /trace-one/);
});

test('only valid JSON objects and arrays keep raw output formatting', () => {
  assert.equal(isStructuredRuntimeOutput('  {"path":"file","lines":[1,2]}'), true);
  assert.equal(isStructuredRuntimeOutput('[1, 2]'), true);
  assert.equal(isStructuredRuntimeOutput('[report](https://example.test)'), false);
  assert.equal(isStructuredRuntimeOutput('{"incomplete":'), false);
  assert.equal(isStructuredRuntimeOutput('42'), false);
});
