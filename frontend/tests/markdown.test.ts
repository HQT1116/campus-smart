import assert from 'node:assert/strict'
import test from 'node:test'
import { renderMarkdown } from '../src/utils/markdown.ts'

test('renders assistant Markdown syntax as formatted HTML', () => {
  const html = renderMarkdown('# 标题\n\n- **重点**\n- `代码`\n\n```ts\nconst answer = true\n```')

  assert.match(html, /<h1>标题<\/h1>/)
  assert.match(html, /<strong>重点<\/strong>/)
  assert.match(html, /<code>代码<\/code>/)
  assert.match(html, /<pre><code class="language-ts">/)
})

test('escapes raw HTML and adds safe attributes to external links', () => {
  const html = renderMarkdown('<script>alert(1)</script>\n\n[校园官网](https://example.com)\n\n[危险](javascript:alert(1))\n\n[邮件](mailto:help@example.com)')

  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/)
  assert.match(html, /href="https:\/\/example\.com"/)
  assert.match(html, /target="_blank"/)
  assert.match(html, /rel="noopener noreferrer nofollow"/)
  assert.doesNotMatch(html, /href="javascript:alert/)
  assert.doesNotMatch(html, /href="mailto:/)
})
