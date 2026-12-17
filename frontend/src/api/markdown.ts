import type { Citation } from './chat'
import MarkdownIt from 'markdown-it'

export function clickedCitation(event: MouseEvent, citations: Citation[]): Citation | undefined {
  const button = event.target instanceof Element ? event.target.closest<HTMLElement>('[data-citation]') : null
  return citations.find(item => item.id === button?.dataset.citation)
}

// 流式增量复用解析器，每次渲染的可点击引用仍由当次回答独立提供。
const md = new MarkdownIt({ html: false, linkify: false, typographer: false })
md.renderer.rules.image = () => ''
md.validateLink = (url) => /^https?:\/\//i.test(url)
md.renderer.rules.link_open = (tokens, index, options, _env, self) => {
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  tokens[index]!.attrSet('target', '_blank')
  return self.renderToken(tokens, index, options)
}
md.renderer.rules.text = (tokens, index, _options, env) =>
  md.utils
    .escapeHtml(tokens[index]!.content)
    .replace(/\[(E\d+)\]/g, (original: string, id: string) =>
      env?.allowed instanceof Set && env.allowed.has(id)
        ? `<button type="button" class="citation-link" data-citation="${id}" aria-label="查看引用${id}">[${id}]</button>`
        : original,
    )

export function renderAnswer(text: string, validIds: string[]): string {
  return md.render(text, { allowed: new Set(validIds.filter(id => /^E\d+$/.test(id))) })
}
