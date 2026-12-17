import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import SourcePanel from '../src/components/SourcePanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())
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
