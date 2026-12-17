import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiClient } from '../src/api/client'
import ChatPanel from '../src/components/ChatPanel.vue'

const props = {
  client: new ApiClient('test', () => undefined), scope: { ids: ['kb'], names: { kb: '手册库' } },
  invalidation: 0, searchOptions: { product_version: 'v2', project_tag: '网关' },
}
const citation = {
  id: 'E1', filename: '配置.md', start_line: 2, end_line: 4, text: '重试间隔默认 5 秒。',
  document_id: 'd', generation_id: 'g', upload_id: 'u', title_path: [], product_version: 'v2',
}
function frame(event: string, data: object): string {
  return 'event: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n'
}
const progress = frame('status', {
  stage: 'deep_search', rounds: 2, tool_calls: 3, stop_reason: 'round_budget',
  queries: ['<img src=x onerror=alert(1)>'], unresolved: ['何时停止重试？'],
  query_bytes: 30, query_byte_budget: 4096, reserved_tokens: { embedding: 90 },
}) + frame('evidence', { citations: [citation] })
const done = frame('done', {
  status: 'answered', answer: '重试间隔 5 秒[E1]', citation_ids: ['E1'],
  reserved_tokens: { embedding: 90, answer: 300 },
})
afterEach(() => vi.unstubAllGlobals())

async function mountTemporaryChat() {
  const wrapper = mount(ChatPanel, { props, global: { stubs: { ConversationPanel: true } } })
  await wrapper.get('.temporary-toggle').trigger('click')
  return wrapper
}

it('模型决定进入综合回答时，规划用量与工具调用次数分别展示', async () => {
  const planned = frame('status', {
    stage: 'deep_search', rounds: 1, tool_calls: 2, stop_reason: 'synthesize',
    queries: ['如何重试'], unresolved: [], planner_calls: 1,
    planner_usage: { input_tokens: 60, output_tokens: 10, total_tokens: 70 },
    reserved_tokens: { embedding: 90, planner: 110 },
  })
  vi.stubGlobal('fetch', vi.fn(async () => new Response(planned +
    frame('done', { status: 'answered', answer: '已查证', citation_ids: [] }))))
  const wrapper = await mountTemporaryChat()
  await wrapper.get('select').setValue('deep_search')
  await wrapper.get('#question').setValue('如何重试')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  const trace = wrapper.get('[aria-label="深入检索记录"]').text()
  for (const text of ['已有证据可进入综合回答', '调用工具 2 次', '模型判断 1 次', '70 token', '200 token'])
    expect(trace).toContain(text)
  wrapper.unmount()
})

it('显式深入模式传递原筛选并显示检索范围、轮数、来源和未查明事项', async () => {
  const fetchMock = vi.fn(async () => new Response(progress + done))
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = await mountTemporaryChat()
  const mode = wrapper.get('select[aria-label="任务类型"]')
  await mode.setValue('deep_search')
  await wrapper.get('#question').setValue('怎样重试？')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(fetchMock).toHaveBeenCalledWith('/api/chat/stream', expect.objectContaining({
    body: JSON.stringify({ question: '怎样重试？', knowledge_base_ids: ['kb'], options: props.searchOptions, deep_search: true }),
  }))
  const trace = wrapper.get('[aria-label="深入检索记录"]')
  for (const text of ['手册库', '网关', 'v2', '2 轮', '3 次', '达到检索轮数上限', '配置.md', '何时停止重试？', '<img'])
    expect(trace.text()).toContain(text)
  expect(trace.find('img').exists()).toBe(false)
  expect(trace.text()).toContain('30 / 4096 字节')
  expect(trace.text()).toContain('390 token')
  await wrapper.get('[data-citation="E1"]').trigger('click')
  expect(wrapper.emitted('source')?.at(-1)).toEqual([citation])
  await mode.setValue('qa')
  expect(wrapper.find('[aria-label="深入检索记录"]').exists()).toBe(false)
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(fetchMock).toHaveBeenLastCalledWith('/api/chat/stream', expect.objectContaining({
    body: JSON.stringify({ question: '怎样重试？', knowledge_base_ids: ['kb'], options: props.searchOptions }),
  }))
  expect(wrapper.find('[aria-label="深入检索记录"]').exists()).toBe(false)
  wrapper.unmount()
})

it('恢复深入检索会话，并允许核对预算耗尽时查到的来源', async () => {
  const saved = { id: 's', title: '查证', scope: { knowledge_base_ids: ['kb'], deep_search: true } }
  const requests: object[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith('/conversations')) return Response.json([saved])
    if (url.includes('/conversations/s?')) return Response.json({ ...saved, turns: [] })
    requests.push(JSON.parse(String(init.body)))
    return new Response(progress + frame('done', {
      status: 'search_incomplete', answer: '已取得的来源 [E1]', citation_ids: ['E1'],
    }))
  }))
  const wrapper = mount(ChatPanel, { props })
  await flushPromises()
  await wrapper.findAll('button').find(b => b.text() === '查证')!.trigger('click')
  await flushPromises()
  const mode = wrapper.get<HTMLSelectElement>('[aria-label="任务类型"]')
  expect(mode.element.value).toBe('deep_search')
  await wrapper.get('#question').setValue('请查明')
  await wrapper.get('.question-form').trigger('submit')
  await flushPromises()
  expect(requests[0]).toMatchObject({ conversation_id: 's', deep_search: true })
  expect(wrapper.text()).toContain('深入检索未完成')
  await wrapper.get('[data-citation="E1"]').trigger('click')
  expect(wrapper.emitted('source')?.at(-1)).toEqual([citation])
  await wrapper.findAll('button').find(b => b.text() === '新对话')!.trigger('click')
  expect(mode.element.value).toBe('qa')
  expect(wrapper.text()).not.toContain(citation.text)
  wrapper.unmount()
})

it('主动停止会撤下轨迹，迟到的证据和完成事件不会重建来源', async () => {
  let pending!: ReadableStreamDefaultController<Uint8Array>
  let signal!: AbortSignal
  vi.stubGlobal('fetch', vi.fn(async (_url: string, init: RequestInit) => {
    signal = init.signal as AbortSignal
    return new Response(new ReadableStream({ start(controller) {
      pending = controller
      controller.enqueue(new TextEncoder().encode(progress))
    } }))
  }))
  const wrapper = await mountTemporaryChat()
  await wrapper.get('select').setValue('deep_search')
  await wrapper.get('#question').setValue('问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain(citation.text)
  await wrapper.get('button.secondary').trigger('click')
  expect(signal.aborted).toBe(true)
  pending.enqueue(new TextEncoder().encode(progress + done))
  pending.close()
  await flushPromises()
  expect(wrapper.text()).toContain('已停止 · 回答未完成')
  expect(wrapper.find('[aria-label="深入检索记录"]').exists()).toBe(false)
  expect(wrapper.find('[data-citation]').exists()).toBe(false)
  wrapper.unmount()
})

it.each([false, true])('深入检索超时后按 clear_evidence=%s 决定是否展示已取得片段', async (clear) => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(progress + frame('error', {
    code: 'deep_timeout', message: '深入检索已超时', clear_evidence: clear,
  }))))
  const wrapper = await mountTemporaryChat()
  await wrapper.get('select').setValue('deep_search')
  await wrapper.get('#question').setValue('问题')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('超时')
  expect(wrapper.text().includes(citation.text)).toBe(!clear)
  expect(wrapper.text().includes('何时停止重试？')).toBe(!clear)
  expect(wrapper.find('[data-citation]').exists()).toBe(false)
  await wrapper.setProps({ invalidation: 1 })
  expect(wrapper.text()).not.toContain(citation.text)
  wrapper.unmount()
})

it('超时后可立即重问，429 错误显示在新轮且不再展示旧来源或预算', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(new Response(progress + frame('error', {
      code: 'deep_timeout', message: '深入检索已超时', clear_evidence: false,
    })))
    .mockResolvedValueOnce(Response.json({ detail: '上一轮正在释放资源，请稍后重试。' }, { status: 429 })))
  const wrapper = await mountTemporaryChat()
  await wrapper.get('select').setValue('deep_search')
  await wrapper.get('#question').setValue('第一问')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.text()).toContain(citation.text)
  expect(wrapper.text()).toContain('90 token')
  await wrapper.get('#question').setValue('第二问')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('正在释放资源')
  expect(wrapper.get('.question-bubble').text()).toBe('第二问')
  expect(wrapper.find('[aria-label="深入检索记录"]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain(citation.text)
  wrapper.unmount()
})
