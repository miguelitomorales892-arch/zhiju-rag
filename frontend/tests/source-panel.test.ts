import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import SourcePanel from '../src/components/SourcePanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())

it('未选文档时隐藏整栏，预览按真实行号追加内容，不伪造引用', async () => {
  const source = Array.from({ length: 201 }, (_, index) => `配置项-${index + 1}`).join('\r\n')
  const fetcher = vi.fn().mockResolvedValueOnce(new Response(source))
  vi.stubGlobal('fetch', fetcher)
  const doc = { document_id: 'doc', generation_id: 'published', filename: 'settings.md' }
  const wrapper = mount(SourcePanel, {
    attachTo: document.body, props: { client: new ApiClient('test', () => undefined), citation: null },
  })
  expect(wrapper.isVisible()).toBe(false)
  expect(fetcher).not.toHaveBeenCalled()
  await wrapper.setProps({ citation: doc })
  await flushPromises()
  expect(wrapper.isVisible()).toBe(true)
  expect(wrapper.get('h2').text()).toBe('文档预览')
  expect(fetcher.mock.calls[0][0]).toBe('/api/documents/doc/source?generation_id=published')
  expect(wrapper.find('.highlighted').exists()).toBe(false)
  expect(wrapper.findAll('.line-number')).toHaveLength(200)
  await wrapper.get('.source-more').trigger('click')
  expect(wrapper.findAll('.line-number').at(-1)?.text()).toBe('201')
  expect(wrapper.text()).toContain('配置项-201')
  expect(fetcher).toHaveBeenCalledOnce()
  await wrapper.get('.source-close').trigger('click')
  expect(wrapper.emitted('close')).toHaveLength(1)
  await wrapper.setProps({ citation: null })
  expect(wrapper.isVisible()).toBe(false)
  expect(wrapper.text()).not.toContain('配置项-201')
  wrapper.unmount()
})

it('Esc 关闭原文后恢复打开它的按钮焦点，迟到的预览不会覆盖新引用', async () => {
  let finishOld!: (response: Response) => void
  const pending = new Promise<Response>(resolve => { finishOld = resolve })
  const fetcher = vi.fn().mockReturnValueOnce(pending).mockResolvedValueOnce(new Response('前文\n实际引用\n后文'))
  vi.stubGlobal('fetch', fetcher)
  const doc = { document_id: 'doc', generation_id: 'g1', filename: 'guide.md' }
  const button = document.createElement('button')
  document.body.appendChild(button)
  const wrapper = mount(SourcePanel, {
    attachTo: document.body, props: { client: new ApiClient('test', () => undefined), citation: null },
  })
  try {
    await wrapper.setProps({ citation: doc })
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.element)
    button.focus()
    await wrapper.setProps({ citation: {
      ...doc, id: 'E1', generation_id: 'g2', upload_id: 'up', text: '实际引用',
      start_line: 2, end_line: 2, title_path: ['说明'], product_version: 'v2',
    } })
    finishOld(new Response('迟到的文档预览'))
    await flushPromises()
    expect(wrapper.get('h2').text()).toBe('引用原文')
    expect(wrapper.text()).not.toContain('迟到的文档预览')
    expect(wrapper.get('.highlighted code').text()).toBe('实际引用')
    expect(wrapper.get('.highlighted .line-number').text()).toBe('2')
    await wrapper.get('.source-lines').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(document.activeElement).toBe(button)
  } finally {
    wrapper.unmount()
    button.remove()
  }
})

it('历史来源显示当时原文和明确状态，切换引用清除旧状态', async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(new Response('旧版原文', { headers: { 'X-Source-State': 'historical' } }))
    .mockResolvedValueOnce(new Response('当前原文', { headers: { 'X-Source-State': 'current' } }))
  vi.stubGlobal('fetch', fetcher)
  const citation = { id: 'E1', document_id: 'doc', generation_id: 'old', upload_id: 'u', filename: 'guide.md', text: '旧版原文', start_line: 1, end_line: 1, title_path: [], product_version: '1.0' }
  const wrapper = mount(SourcePanel, { props: { client: new ApiClient('test', () => undefined), citation } })
  await flushPromises()
  expect(wrapper.text()).toContain('历史版本')
  expect(wrapper.text()).toContain('旧版原文')
  await wrapper.setProps({ citation: { ...citation, generation_id: 'new' } })
  await flushPromises()
  expect(wrapper.text()).not.toContain('历史版本')
  expect(wrapper.text()).toContain('当前原文')
  wrapper.unmount()
})
it('网页来源显示安全外链与快照时间，切换后清除旧外链', async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(new Response('snapshot', { headers: { 'X-Source-Url': 'https://docs.python.org/3/', 'X-Source-Fetched-At': '2026-11-05T00:00:00Z', 'X-Source-Hash': 'a'.repeat(64) } }))
    .mockResolvedValueOnce(new Response('unsafe', { headers: { 'X-Source-Url': 'javascript:alert(1)' } }))
  vi.stubGlobal('fetch', fetcher)
  const citation = { id: 'E1', document_id: 'doc', generation_id: 'old', upload_id: 'u', filename: 'guide.html', text: 'snapshot', start_line: 1, end_line: 1, title_path: [], product_version: null }
  const wrapper = mount(SourcePanel, { props: { client: new ApiClient('test', () => undefined), citation } })
  await flushPromises()
  expect(wrapper.get('a').attributes('href')).toBe('https://docs.python.org/3/')
  expect(wrapper.get('a').attributes('rel')).toContain('noreferrer')
  expect(wrapper.text()).toContain('2026-11-05')
  await wrapper.setProps({ citation: { ...citation, generation_id: 'new' } }); await flushPromises()
  expect(wrapper.find('a').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('2026-11-05')
  wrapper.unmount()
})
