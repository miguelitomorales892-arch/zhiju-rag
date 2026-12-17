import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ChatPanel from '../src/components/ChatPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())
const evidence = {
  id: 'E1',
  document_id: 'doc',
  generation_id: 'generation',
  upload_id: 'revision',
  filename: '指南.md',
  text: '重试5秒',
  start_line: 1,
  end_line: 1,
  title_path: [],
  product_version: null,
}
function event(name: string, data: object): string {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`
}

it('问答发送重排选项并展示降级状态', async () => {
  const fetchMock = vi.fn().mockResolvedValue(new Response(
    event('evidence', { citations: [evidence], rerank_status: 'fallback_timeout' }) +
    event('done', { status: 'answered', answer: '重试5秒[E1]', citation_ids: ['E1'] }),
  ))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(ChatPanel, { props: {
    client: new ApiClient('test', () => undefined), knowledgeBase: 'kb',
    libraryName: '技术库', invalidation: 0,
    searchOptions: { rerank: true, expand_context: true },
  } })
  await wrapper.get('textarea').setValue('问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(JSON.parse(fetchMock.mock.calls[0]?.[1].body).options.rerank).toBe(true)
  expect(wrapper.text()).toContain('重排暂不可用，已使用原检索顺序')
  wrapper.unmount()
})

it('有效引用可打开对应原文，未知引用不是按钮', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValue(
        new Response(
          event('evidence', { citations: [evidence] }) +
            event('done', {
              status: 'citation_invalid',
              answer: '重试[E1]，无效[E99]',
              citation_ids: ['E1'],
            }),
        ),
      ),
  )
  const wrapper = mount(ChatPanel, {
    props: {
      client: new ApiClient('test-token', () => undefined),
      knowledgeBase: 'kb',
      libraryName: '技术库',
      invalidation: 0,
    },
  })
  await wrapper.get('textarea').setValue('间隔？')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.find('[data-citation="E99"]').exists()).toBe(false)
  await wrapper.get('[data-citation="E1"]').trigger('click')
  expect(wrapper.emitted('source')?.[0]?.[0]).toEqual(evidence)
  expect(wrapper.text()).toContain('引用未通过校验')
  wrapper.unmount()
})

it('停止生成会中止请求，保留部分回答并标记未完成', async () => {
  let signal: AbortSignal | null = null
  vi.stubGlobal(
    'fetch',
    vi.fn((_url: string, init: RequestInit) => {
      signal = init.signal as AbortSignal
      return Promise.resolve(
        new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(new TextEncoder().encode(event('delta', { text: '部分回答' })))
              signal!.addEventListener('abort', () => controller.close())
            },
          }),
        ),
      )
    }),
  )
  const wrapper = mount(ChatPanel, {
    props: {
      client: new ApiClient('test-token', () => undefined),
      knowledgeBase: 'kb',
      libraryName: '技术库',
      invalidation: 0,
    },
  })
  await wrapper.get('textarea').setValue('问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  await wrapper.get('button.secondary').trigger('click')
  await flushPromises()
  expect((signal as AbortSignal | null)?.aborted).toBe(true)
  expect(wrapper.text()).toContain('已停止 · 回答未完成')
  expect(wrapper.text()).toContain('部分回答')
  wrapper.unmount()
})

it('401 清除当前会话，访问令牌不写入 URL', async () => {
  const expired = vi.fn()
  const fetchMock = vi
    .fn()
    .mockResolvedValue(new Response('{"detail":"请重新登录"}', { status: 401 }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(new ApiClient('private-token', expired).json('/auth/me')).rejects.toThrow(
    '请重新登录',
  )
  expect(expired).toHaveBeenCalledOnce()
  expect(fetchMock.mock.calls[0]?.[0]).not.toContain('private-token')
})
