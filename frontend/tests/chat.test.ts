import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ChatPanel from '../src/components/ChatPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})
const chatProps = {
  client: new ApiClient('test', () => undefined), knowledgeBase: 'kb',
  libraryName: '技术库', invalidation: 0,
}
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

it('默认筛选不显示范围变更，输入法选词和普通换行不发送，快捷键只发送一次', async () => {
  const fetch = vi.fn(async () => new Response(event('done', {
    answer: '没有相关证据', citation_ids: [], status: 'insufficient_evidence',
  })))
  vi.stubGlobal('fetch', fetch)
  const wrapper = mount(ChatPanel, { props: chatProps })
  await wrapper.setProps({ searchOptions: { unknown_version: false, document_types: [] } })
  expect(wrapper.text()).not.toContain('筛选条件已变更')
  await wrapper.setProps({ searchOptions: { project_tag: '新项目' } })
  expect(wrapper.text()).toContain('筛选条件已变更，下次提问时生效')
  const input = wrapper.get('#question')
  await input.setValue('如何配置？')
  await input.trigger('keydown', { key: 'Enter' })
  await input.trigger('keydown', { key: 'Enter', ctrlKey: true, isComposing: true })
  expect(fetch).not.toHaveBeenCalled()
  await input.trigger('keydown', { key: 'Enter', ctrlKey: true })
  await flushPromises()
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(wrapper.text()).toContain('没有相关证据')
  wrapper.unmount()
})

it('按实际阶段和等待时间更新进度，完成前可见正文，完成后停止计时', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'performance'] })
  let stream!: ReadableStreamDefaultController<Uint8Array>
  vi.stubGlobal('fetch', vi.fn(async () => new Response(new ReadableStream({
    start(controller) { stream = controller },
  }))))
  const wrapper = mount(ChatPanel, { props: chatProps })
  await wrapper.get('#question').setValue('重试时间？')
  await wrapper.get('.question-form').trigger('submit')
  await vi.advanceTimersByTimeAsync(2000)
  expect(wrapper.get('.conversation').text()).toContain('正在查找证据')
  expect(wrapper.get('[role="timer"]').text()).toContain('2.0 秒')

  const send = async (name: string, data: object) => {
    stream.enqueue(new TextEncoder().encode(event(name, data)))
    await flushPromises()
  }
  await send('start', { request_id: 'stream' })
  await send('evidence', { citations: [evidence] })
  await send('status', { stage: 'generating' })
  expect(wrapper.get('.conversation').text()).toContain('正在生成回答')
  expect(wrapper.get('[role="timer"]').text()).toContain('2.0 秒')
  expect(wrapper.get('.request-detail').text()).not.toContain('收到首段正文')
  await vi.advanceTimersByTimeAsync(500)
  await send('delta', { text: '重试' })
  expect(wrapper.get('.answer-body').text()).toBe('重试')
  await vi.advanceTimersByTimeAsync(500)
  await send('delta', { text: '5秒[E1]' })
  expect(wrapper.get('.answer-body').text()).toBe('重试5秒[E1]')
  expect(wrapper.find('[data-citation]').exists()).toBe(false)
  await send('done', { status: 'answered', answer: '重试5秒[E1]', citation_ids: ['E1'] })
  stream.close()
  expect(wrapper.find('[data-citation="E1"]').exists()).toBe(true)
  expect(wrapper.get('.request-detail').text()).toContain('浏览器收到首段正文用时 2.50 秒')
  expect(wrapper.find('[role="timer"]').exists()).toBe(false)
  expect(vi.getTimerCount()).toBe(0)
  const input = wrapper.get<HTMLTextAreaElement>('#question')
  expect(input.element.value).toBe('')
  await wrapper.get('.edit-question').trigger('click')
  expect(input.element.value).toBe('重试时间？')
  await input.setValue('未发送的新问题')
  await wrapper.setProps({ invalidation: 1 })
  expect(wrapper.find('.answer-body').exists()).toBe(false)
  expect(input.element.value).toBe('未发送的新问题')
  await wrapper.get('.question-form').trigger('submit')
  await send('start', { request_id: 'whole' })
  await send('delta', { text: '  ' })
  await vi.advanceTimersByTimeAsync(800)
  await send('done', { status: 'insufficient_evidence', answer: '未找到依据', citation_ids: [] })
  stream.close()
  expect(wrapper.get('.request-detail').text()).toContain('浏览器收到首段正文用时 0.80 秒')
  wrapper.unmount()
})

it('持久会话限流、流内失败或停止均保留可编辑问题，仅手动重试，成功后清空', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: '请稍后重试' }, { status: 429 }))
    .mockResolvedValueOnce(new Response(event('error', { code: 'model_unavailable', message: '模型不可用' })))
    .mockImplementationOnce(async (_url: string, init: RequestInit) => new Response(new ReadableStream({
      start(controller) { init.signal?.addEventListener('abort', () => controller.close()) },
    })))
    .mockResolvedValueOnce(new Response(event('done', { status: 'answered', answer: '成功', citation_ids: [] })))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(ChatPanel, { props: chatProps, global: { stubs: { ConversationPanel: true } } })
  await wrapper.get('.chat-tools button').trigger('click')
  wrapper.getComponent({ name: 'ConversationPanel' }).vm.$emit('select', { id: 'c1' })
  await flushPromises()
  const input = wrapper.get<HTMLTextAreaElement>('#question')
  for (let i = 1; i <= 3; i++) {
    await input.setValue('问题' + i)
    await wrapper.get('.question-form').trigger('submit')
    await flushPromises()
    if (i === 3) await wrapper.get('.question-form .secondary').trigger('click')
    expect(fetchMock).toHaveBeenCalledTimes(i)
    expect(input.element.disabled).toBe(false)
    expect(input.element.value).toBe('问题' + i)
    expect(wrapper.get('.question-form .primary').text()).toContain('重新发送')
  }
  await wrapper.get('.question-form').trigger('submit')
  await flushPromises()
  expect(JSON.parse(fetchMock.mock.calls[3]![1].body)).toMatchObject({ conversation_id: 'c1', question: '问题3' })
  expect(input.element.value).toBe('')
  await input.setValue('会话内草稿')
  wrapper.getComponent({ name: 'ConversationPanel' }).vm.$emit('select', { id: 'c2' })
  await flushPromises()
  expect(input.element.value).toBe('')
  expect(wrapper.find('.question-bubble').exists()).toBe(false)
  wrapper.unmount()
})

it('来源失效清空问题和不完整回答，切换知识库也会清除重试草稿', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(new Response(
      event('delta', { text: '失效内容' }) +
      event('error', { code: 'source_unavailable', clear_evidence: true, message: '来源不可用' }),
    ))
    .mockResolvedValueOnce(new Response(null, { status: 429 })))
  const wrapper = mount(ChatPanel, { props: chatProps })
  const input = wrapper.get<HTMLTextAreaElement>('#question')
  await input.setValue('原问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(input.element.value).toBe('')
  expect(wrapper.text()).not.toMatch(/原问题|失效内容/)
  expect(wrapper.get('[role="alert"]').text()).toContain('来源不可用')
  await input.setValue('另一个问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  await wrapper.setProps({ knowledgeBase: 'other' })
  expect(input.element.value).toBe('')
  expect(wrapper.text()).not.toContain('另一个问题')
  wrapper.unmount()
})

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
