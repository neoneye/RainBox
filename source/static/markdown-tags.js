// Tags in chat markdown that are not formatting HTML are shown as text.
//
// marked passes anything tag-shaped through as raw HTML, and DOMPurify then
// drops an element it does not know while keeping its text — so a reply that
// mentions <hello> or wraps a passage in <thinking>…</thinking> rendered a
// blank where the tag was. installTagEscaping hooks marked's html renderer:
// each raw-HTML token is checked tag by tag, a tag whose name is not in
// FORMATTING_TAGS is escaped so it reads as written, and formatting tags stay
// HTML for DOMPurify to sanitize as before. Code spans and code blocks never
// reach the hook (marked escapes them itself), so tags there are untouched.
(function (root) {
  'use strict';

  // HTML that reads as formatting in a chat message. Everything else —
  // made-up tags, XML, and elements DOMPurify removes outright (script,
  // style, iframe, form…) — is escaped and shown as text.
  const FORMATTING_TAGS = new Set([
    'a', 'abbr', 'b', 'bdi', 'bdo', 'blockquote', 'br', 'caption', 'center',
    'cite', 'code', 'col', 'colgroup', 'dd', 'del', 'details', 'dfn', 'div',
    'dl', 'dt', 'em', 'figcaption', 'figure', 'font', 'h1', 'h2', 'h3', 'h4',
    'h5', 'h6', 'hr', 'i', 'img', 'ins', 'kbd', 'li', 'mark', 'ol', 'p',
    'pre', 'q', 'rp', 'rt', 'ruby', 's', 'samp', 'small', 'span', 'strike',
    'strong', 'sub', 'summary', 'sup', 'table', 'tbody', 'td', 'tfoot', 'th',
    'thead', 'time', 'tr', 'tt', 'u', 'ul', 'var', 'wbr',
  ]);

  // An opening, closing or self-closing tag: a name, then attributes that
  // hold no angle bracket. Comments and doctypes do not match and are left
  // for DOMPurify, which removes them.
  const TAG = /<(\/?)([A-Za-z][A-Za-z0-9:._-]*)((?:\s[^<>]*)?)>/g;

  function escapeHtml(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  // The raw HTML with every non-formatting tag escaped; formatting tags and
  // the text between tags are left as they are.
  function escapeNonHtmlTags(raw) {
    return raw.replace(TAG, function (whole, slash, name) {
      return FORMATTING_TAGS.has(name.toLowerCase()) ? whole : escapeHtml(whole);
    });
  }

  // Hook marked's raw-HTML renderer (marked 12: html(text, block)). An inline
  // token is replaced in place. A block token that held an escaped tag is
  // parsed again as markdown: CommonMark makes a line holding only an unknown
  // tag the start of an HTML block, so the paragraphs under it would
  // otherwise come out as unformatted raw text.
  function installTagEscaping(marked, options) {
    marked.use({
      renderer: {
        html: function (text, block) {
          const safe = escapeNonHtmlTags(text);
          if (safe === text) return text;
          return block ? marked.parse(safe, options) : safe;
        },
      },
    });
  }

  const api = { FORMATTING_TAGS, escapeNonHtmlTags, installTagEscaping };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.markdownTags = api;
})(typeof window !== 'undefined' ? window : this);
