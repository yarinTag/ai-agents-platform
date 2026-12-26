import { createElement } from 'react';
import type { Root } from 'hast';
import type { Options } from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import remarkGfm from 'remark-gfm';
import { visit } from 'unist-util-visit';

const MAX_HIGHLIGHT_BLOCK_CHARS = 8192;
const MAX_HIGHLIGHT_DOCUMENT_CHARS = 24576;

function limitCodeHighlighting() {
  return (tree: Root) => {
    let remaining = MAX_HIGHLIGHT_DOCUMENT_CHARS;
    visit(tree, 'element', (node, _index, parent) => {
      if (node.tagName !== 'code' || parent?.type !== 'element' || parent.tagName !== 'pre') return;
      const classes = Array.isArray(node.properties.className) ? node.properties.className : [];
      if (!classes.some(value => typeof value === 'string' && /^(?:language|lang)-/.test(value))) return;

      const size = node.children.reduce((length, child) => length + (
        child.type === 'text' ? child.value.length : MAX_HIGHLIGHT_BLOCK_CHARS + 1), 0);
      if (size > MAX_HIGHLIGHT_BLOCK_CHARS || size > remaining) {
        node.properties.className = [...classes, 'no-highlight'];
      } else {
        remaining -= size;
      }
    });
  };
}

export function runtimeMarkdownOptions(prefix: string): Options {
  return {
    skipHtml: true,
    remarkPlugins: [remarkGfm],
    rehypePlugins: [limitCodeHighlighting, [rehypeHighlight, { detect: false, plainText: ['text', 'txt'] }]],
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
