import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import RetrievalPanel from '../src/components/RetrievalPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())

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
