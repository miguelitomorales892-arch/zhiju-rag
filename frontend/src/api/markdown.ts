import type { Citation } from './chat'
import MarkdownIt from 'markdown-it'

export function clickedCitation(event: MouseEvent, citations: Citation[]): Citation | undefined {
  const button = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-citation]') : null
  return citations.find(item => item.id === button?.dataset.citation)
}

/** 禁用原始 HTML 和图片；引用按钮只能来自服务端最终校验集合。 */
export function renderAnswer(text: string, validIds: string[]): string {
  const md = new MarkdownIt({ html: false, linkify: false, typographer: false })
  const allowed = new Set(validIds.filter((id) => /^E\d+$/.test(id)))
  md.renderer.rules.image = () => ''
  md.validateLink = (url) => /^https?:\/\//i.test(url)
  md.renderer.rules.link_open = (tokens, index, options, _env, self) => {
    tokens[index]!.attrSet('rel', 'noopener noreferrer')
    tokens[index]!.attrSet('target', '_blank')
    return self.renderToken(tokens, index, options)
  }
  md.renderer.rules.text = (tokens, index) =>
    md.utils
      .escapeHtml(tokens[index]!.content)
      .replace(/\[(E\d+)\]/g, (original: string, id: string) =>
        allowed.has(id)
          ? `<button type="button" class="citation-link" data-citation="${id}" aria-label="查看引用${id}">[${id}]</button>`
          : original,
      )
  return md.render(text)
}
