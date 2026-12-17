import DOMPurify from 'dompurify';
import { micromark } from 'micromark';
import { safeCardLink } from '../shared/adaptive-cards';

export const renderMarkdown = (text: string) => micromark(text, {
  allowDangerousHtml: false,
  allowDangerousProtocol: false
});

export function sanitizeHtml(content: string | DocumentFragment): DocumentFragment {
  const clean = DOMPurify.sanitize(content, {
    RETURN_DOM_FRAGMENT: true,
    ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'del', 'a', 'ul', 'ol', 'li', 'blockquote', 'pre', 'code',
      'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'span'],
    ALLOWED_ATTR: ['href', 'title', 'class', 'start'],
    ALLOW_DATA_ATTR: false
  });
  for (const link of clean.querySelectorAll('a[href]')) {
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener noreferrer');
  }
  return clean;
}

export function renderCardMarkdown(text: string): string {
  const clean = sanitizeHtml(renderMarkdown(text));
  for (const link of clean.querySelectorAll('a[href]')) {
    const url = safeCardLink(link.getAttribute('href'));
    if (url) link.setAttribute('href', url);
    else link.removeAttribute('href');
  }
  const container = document.createElement('div');
  container.append(clean);
  return container.innerHTML;
}
