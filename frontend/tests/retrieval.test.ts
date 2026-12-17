import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import RetrievalPanel from '../src/components/RetrievalPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())

const props = {
  client: new ApiClient('test', () => undefined), knowledgeBase: 'kb',
  admin: false, invalidation: 0,
}

it('检索入口直接可用，原文定位与转到问答均使用本次结果，换库清空检索词', async () => {
  const hit = {
    chunk_id: 'c', document_id: 'd', generation_id: 'g', upload_id: 'u',
    filename: '部署指南.md', title_path: ['服务配置'], start_line: 10, end_line: 16,
    document_type: 'markdown', product_version: 'v2', text: '启动前检查端口。',
  }
  const fetchMock = vi.fn().mockResolvedValue(Response.json({ results: [hit], mode: 'hybrid', request_id: 'r' }))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(RetrievalPanel, { props })
  expect(wrapper.get('h1').text()).toBe('资料检索')
  expect(wrapper.get('form').element.closest('details')).toBeNull()
  expect(wrapper.text()).toContain('不会调用回答模型')
  expect(wrapper.find('.retrieval-results').exists()).toBe(false)
  const input = wrapper.get<HTMLInputElement>('[aria-label="检索问题"]')
  await input.setValue('端口配置')
  await wrapper.get('form').trigger('submit')
  await input.setValue('尚未发送的修改')
  await flushPromises()
  const results = wrapper.get('.retrieval-results')
  for (const text of ['端口配置', hit.filename, '第 10–16 行', hit.text])
    expect(results.text()).toContain(text)
  await results.get('li button').trigger('click')
  expect(wrapper.emitted('source')?.[0]).toEqual([{ ...hit, id: 'R1' }])
  await wrapper.setProps({ chatBusy: true })
  expect(results.get('.ask-button').attributes('disabled')).toBeDefined()
  expect(results.get('.ask-button').text()).toBe('问答进行中')
  await wrapper.setProps({ chatBusy: false })
  await results.get('.ask-button').trigger('click')
  expect(wrapper.emitted('ask')?.[0]).toEqual(['端口配置'])
  expect(fetchMock).toHaveBeenCalledTimes(1)
  await wrapper.setProps({ knowledgeBase: 'another' })
  expect(input.element.value).toBe('')
  expect(wrapper.find('.retrieval-results').exists()).toBe(false)
  wrapper.unmount()
})

it('恢复会话筛选后可从问答直接展开，一次重置恢复默认并保留检索词', async () => {
  const wrapper = mount(RetrievalPanel, { props: { ...props, admin: true } })
  const filters = wrapper.get('details')
  expect(filters.element.open).toBe(false)
  wrapper.vm.restoreOptions({ product_version: 'v2', document_types: ['pdf', 'html'], rerank: false })
  wrapper.vm.openFilters()
  await flushPromises()
  expect(filters.element.open).toBe(true)
  expect(filters.get('summary').text()).toContain('已启用 3 项')
  expect(wrapper.text()).toContain('依据问答')
  const input = wrapper.get<HTMLInputElement>('[aria-label="检索问题"]')
  await input.setValue('权限')
  await wrapper.get('[aria-label="显示检索诊断"]').setValue(true)
  await wrapper.get('.reset-filters').trigger('click')
  expect(wrapper.emitted('options')?.at(-1)?.[0]).toEqual({ unknown_version: false, document_types: [] })
  expect(wrapper.get<HTMLInputElement>('[aria-label="显示检索诊断"]').element.checked).toBe(false)
  expect(input.element.value).toBe('权限')
  wrapper.unmount()
})

it('重排与扩展开关共享给问答，降级有明确提示', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    results: [], mode: 'hybrid', request_id: 'test', rerank_status: 'fallback_timeout',
  })))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(RetrievalPanel, { props: {
    client: new ApiClient('test', () => undefined), knowledgeBase: 'kb',
    admin: false, invalidation: 0,
  } })
  await wrapper.get('[aria-label="重排优化"]').setValue('true')
  await wrapper.get('[aria-label="补充相邻上下文"]').setValue('true')
  expect(wrapper.emitted('options')?.at(-1)?.[0]).toMatchObject({ rerank: true, expand_context: true })
  await wrapper.get('[aria-label="检索问题"]').setValue('如何配置？')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(JSON.parse(fetchMock.mock.calls[0]?.[1].body).options).toMatchObject({ rerank: true, expand_context: true })
  expect(wrapper.text()).toContain('重排暂不可用，已使用原检索顺序')
  wrapper.unmount()
})

it('筛选改变中止旧检索，迟到结果不会覆盖当前界面', async () => {
  let finish: (response: Response) => void = () => undefined
  let signal: AbortSignal | undefined
  vi.stubGlobal(
    'fetch',
    vi.fn((_url: string, init: RequestInit) => {
      signal = init.signal as AbortSignal
      return new Promise<Response>((resolve) => {
        finish = resolve
      })
    }),
  )
  const wrapper = mount(RetrievalPanel, {
    props: {
      client: new ApiClient('test', () => undefined),
      knowledgeBase: 'kb',
      admin: false,
      invalidation: 0,
    },
  })
  await wrapper.get('input[aria-label="检索问题"]').setValue('ERR_AUTH_401')
  await wrapper.get('form').trigger('submit')
  await wrapper.get('select[aria-label="检索方式"]').setValue('keyword')
  expect(signal?.aborted).toBe(true)
  finish(
    new Response(JSON.stringify({ results: [{ filename: '过期结果.md' }] })),
  )
  await flushPromises()
  expect(wrapper.text()).not.toContain('过期结果.md')
  expect(wrapper.text()).not.toContain('显示检索诊断')
  expect(wrapper.emitted('options')?.at(-1)?.[0]).toMatchObject({
    mode: 'keyword',
  })
  wrapper.unmount()
})

it('管理员可独立调试，未知版本条件不会发送具体版本', async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValue(
      new Response(
        JSON.stringify({
          results: [],
          mode: 'keyword',
          request_id: 'test',
          timings: { total_ms: 8 },
        }),
      ),
    )
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(RetrievalPanel, {
    props: {
      client: new ApiClient('test', () => undefined),
      knowledgeBase: 'kb',
      admin: true,
      invalidation: 0,
    },
  })
  await wrapper.get('input[aria-label="检索问题"]').setValue('版本')
  await wrapper.get('input[aria-label="仅未知版本"]').setValue(true)
  await wrapper.get('input[aria-label="显示检索诊断"]').setValue(true)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(fetchMock.mock.calls[0]?.[0]).toContain('/retrieval/debug')
  const body = JSON.parse(fetchMock.mock.calls[0]?.[1].body)
  expect(body.options.unknown_version).toBe(true)
  expect(body.options.product_version).toBeUndefined()
  expect(wrapper.text()).toContain('没有找到符合条件的资料')
  wrapper.unmount()
})
