import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import UploadPreview from '../src/components/UploadPreview.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())
const upload = { id: 'u', original_name: 'guide.html', status: 'parsed', error_code: null }
it('提取预览以文本展示恶意HTML，关闭时清空', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<script>bad()</script>37')))
  const wrapper = mount(UploadPreview, { props: { client: new ApiClient('test', () => undefined), upload } })
  await wrapper.findAll('button')[1]!.trigger('click'); await flushPromises()
  expect(wrapper.find('script').exists()).toBe(false)
  expect(wrapper.find('pre').text()).toContain('<script>bad()</script>37')
  await wrapper.findAll('button')[2]!.trigger('click')
  expect(wrapper.find('pre').exists()).toBe(false)
  wrapper.unmount()
})
it('状态改变后迟到的预览不会重新显示', async () => {
  let resolve!: (response: Response) => void
  vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise<Response>(r => { resolve = r })))
  const wrapper = mount(UploadPreview, { props: { client: new ApiClient('test', () => undefined), upload } })
  await wrapper.findAll('button')[1]!.trigger('click')
  await wrapper.setProps({ upload: { ...upload, status: 'deleted' } })
  resolve(new Response('private old text')); await flushPromises()
  expect(wrapper.text()).not.toContain('private old text')
  wrapper.unmount()
})
it('OCR待复核时提供预览与页级警告', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('# PDF · 第 2 页\n超时37秒')))
  const wrapper = mount(UploadPreview, { props: { client: new ApiClient('test', () => undefined), upload: { ...upload, status: 'needs_review', parse_report: { pages: [{ page: 2, min_score: 0.4, warnings: ['低置信度'] }] } } } })
  expect(wrapper.text()).toContain('低置信度')
  const button = wrapper.findAll('button').find(b => b.text().includes('预览'))
  expect(button).toBeDefined()
  await button!.trigger('click'); await flushPromises()
  expect(wrapper.find('pre').text()).toContain('第 2 页')
  wrapper.unmount()
})
