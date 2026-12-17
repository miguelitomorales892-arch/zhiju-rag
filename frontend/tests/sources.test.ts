import { expect, it } from 'vitest'
import { renderAnswer } from '../src/api/markdown'

it('仅为服务器确认的引用生成按钮，流式草稿不生成链接', () => {
  expect(renderAnswer('结论[E1]及伪引用[E99]', ['E1'])).toContain('data-citation="E1"')
  expect(renderAnswer('结论[E1]及伪引用[E99]', ['E1'])).not.toContain('data-citation="E99"')
  expect(renderAnswer('结论[E1]', [])).not.toContain('<button')
})

it('不执行 HTML、javascript 链接或加载远程图片', () => {
  const html = renderAnswer(
    '<script>alert(1)</script>\n[x](javascript:alert(1))\n![x](https://example.com/track)',
    [],
  )
  expect(html).not.toContain('<script>')
  expect(html).not.toContain('href="javascript:')
  expect(html).not.toContain('<img')
})
