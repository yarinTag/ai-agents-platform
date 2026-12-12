import { createElement } from 'react';
import type { Options } from 'react-markdown';
import remarkGfm from 'remark-gfm';

export function runtimeMarkdownOptions(prefix: string): Options {
  return {
    skipHtml: true,
    remarkPlugins: [remarkGfm],
    remarkRehypeOptions: {
      clobberPrefix: prefix,
      footnoteLabelProperties: { className: ['runtime-markdown-footnotes-label'] },
    },
    urlTransform(value, attr) {
      if (attr !== 'href') return undefined;
      if (value.startsWith(`#${prefix}`)) return value;
      if (!/^https?:\/\//i.test(value)) return undefined;
      try {
        const url = new URL(value);
        return url.username || url.password ? undefined : url.href;
      } catch {
        return undefined;
      }
    },
    components: {
      a: ({ href, children, title, 'aria-label': label, 'aria-describedby': description }) => {
        if (!href) return createElement('span', null, children);
        const target = href.startsWith('#') ? {} : { target: '_blank', rel: 'noopener noreferrer' };
        return createElement('a', {
          href, title, ...target, 'aria-label': label,
          'aria-describedby': description === 'footnote-label' ? `${prefix}footnote-label` : description,
        }, children);
      },
      h2: ({ id, className, children }) => createElement('h2', {
        id: id === 'footnote-label' ? `${prefix}footnote-label` : id, className,
      }, children),
      img: ({ alt }) => alt ? createElement('span', null, alt) : null,
      table: ({ children }) => createElement('div', { className: 'runtime-markdown-table' },
        createElement('table', null, children)),
    },
  };
}

export function isStructuredRuntimeOutput(source: string): boolean {
  const trimmed = source.trimStart();
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return false;
  try {
    const value: unknown = JSON.parse(trimmed);
    return typeof value === 'object' && value !== null;
  } catch {
    return false;
  }
}
