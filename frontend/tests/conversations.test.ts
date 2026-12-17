import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ChatPanel from '../src/components/ChatPanel.vue'
import MemoryPanel from '../src/components/MemoryPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })
const client = new ApiClient('test-user', () => undefined)
const props = { client, scope: { ids: ['kb'], names: { kb: '资料库' } }, invalidation: 0 }
function json(value: unknown): Response { return Response.json(value) }
function frame(event: string, data: object): string {
  return 'event: ' + event + '\ndata: ' + JSON.stringify(data) + '\n\n'
}
async function click(wrapper: VueWrapper, label: string): Promise<void> {
  const button = wrapper.findAll('button').find(b => b.text() === label)
  expect(button, label).toBeDefined()
  await button!.trigger('click')
  await flushPromises()
}
const cite = {
  id: 'E1', document_id: 'doc', generation_id: 'old', upload_id: 'upload',
  filename: '重试指南.md', text: '重试间隔', start_line: 1, end_line: 2, title_path: [], product_version: 'v1',
}
const saved = { id: 'c1', title: '旧会话', scope: { knowledge_base_ids: ['kb'], task: 'qa', options: { product_version: 'v1' } } }
const history = { id: 't1', question: '原问题', retrieval_question: '旧版重试间隔', status: 'answered', scope: saved.scope,
  answer: '曾经的回答[E1]', citations: [cite] }
const created = { id: 'c2', title: '新会话', scope: {} }

it('默认首发才创建对话，追问复用 ID，切换临时问答后独立发送', async () => {
  const posts: object[] = []
  const turns: typeof history[] = []
  const item = { ...created, title: '服务 超时' }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith('/conversations') && !init.method) return json([saved])
    if (url.includes('/c2?')) return json({ ...item, turns })
    const body = JSON.parse(String(init.body))
    posts.push(body)
    if (url.endsWith('/conversations')) return json(item)
    const id = 't' + (turns.length + 1)
    if (body.conversation_id) turns.push({ ...history, id, question: body.question })
    return new Response(frame('status', { stage: 'resolving', turn_id: id })
      + frame('done', { status: 'answered', answer: '回答', citation_ids: [] }))
  }))
  const wrapper = mount(ChatPanel, { props })
  await flushPromises()
  const input = wrapper.get<HTMLTextAreaElement>('#question')
  const send = async (question: string) => {
    await input.setValue(question)
    await wrapper.get('.question-form').trigger('submit')
    await flushPromises()
  }
  expect(wrapper.get('.temporary-toggle').attributes('aria-pressed')).toBe('false')
  expect(posts).toHaveLength(0)
  await send('服务\n超时')
  expect(wrapper.get('.history-title[aria-current="true"]').text()).toBe(item.title)
  expect(wrapper.findAll('.question-bubble')).toHaveLength(1)
  await send('该如何排查？')
  expect(wrapper.findAll('.question-bubble')).toHaveLength(2)
  await input.setValue('另一个问题')
  await click(wrapper, '临时问答')
  expect(wrapper.find('.question-bubble').exists()).toBe(false)
  expect(input.element.value).toBe('另一个问题')
  await wrapper.get('.question-form').trigger('submit')
  await flushPromises()
  await click(wrapper, '新对话')
  await click(wrapper, '新对话')
  expect(wrapper.text()).toContain('连续对话')
  expect(posts).toEqual([
    { title: '服务 超时' },
    { question: '服务\n超时', knowledge_base_ids: ['kb'], conversation_id: 'c2' },
    { question: '该如何排查？', knowledge_base_ids: ['kb'], conversation_id: 'c2' },
    { question: '另一个问题', knowledge_base_ids: ['kb'] },
  ])
  wrapper.unmount()
})

it('建会话失败保留输入，手动重试后取消不会降级为单轮或继续发送', async () => {
  let finish!: (response: Response) => void
  const requests = vi.fn()
    .mockResolvedValueOnce(json([]))
    .mockResolvedValueOnce(Response.json({ detail: '暂时无法创建对话' }, { status: 503 }))
    .mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve }))
  vi.stubGlobal('fetch', requests)
  const wrapper = mount(ChatPanel, { props })
  const input = wrapper.get<HTMLTextAreaElement>('#question')
  await input.setValue('能保留这句话吗')
  await wrapper.get('.question-form').trigger('submit')
  await flushPromises()
  expect(input.element.value).toBe('能保留这句话吗')
  expect(wrapper.text()).toContain('暂时无法创建对话')
  await wrapper.get('.question-form').trigger('submit')
  await click(wrapper, '停止生成')
  finish(json(created))
  await flushPromises()
  expect(requests.mock.calls.map(call => call[0])).toEqual(Array(3).fill('/api/conversations'))
  expect(wrapper.find('.history-title').exists()).toBe(false)
  wrapper.unmount()
})

it('侧栏可重命名和删除当前会话，删除后回到空白多轮对话', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const requests: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    requests.push((init.method ?? 'GET') + ' ' + url)
    if (init.method === 'DELETE') return new Response(null, { status: 204 })
    if (init.method === 'PATCH') return json({ ...created, title: JSON.parse(String(init.body)).title })
    if (url.includes('?offset=')) return json({ ...created, turns: [] })
    return json([created])
  }))
  const wrapper = mount(ChatPanel, { props })
  await flushPromises()
  await click(wrapper, created.title)
  await wrapper.get('.history-actions').trigger('click')
  await wrapper.get('[aria-label="会话名称"]').setValue('新的标题')
  await wrapper.get('.edit-title').trigger('submit')
  await flushPromises()
  expect(wrapper.get('.history-title').text()).toBe('新的标题')
  await wrapper.get('.history-actions').trigger('click')
  await click(wrapper, '删除会话')
  expect(wrapper.text()).toContain('连续对话')
  expect(wrapper.find('.history-title').exists()).toBe(false)
  expect(requests).toEqual(expect.arrayContaining(['PATCH /api/conversations/c2', 'DELETE /api/conversations/c2']))
  wrapper.unmount()
})

it('恢复会话范围、授权历史引用与改写诊断，切换期间的迟到历史不覆盖新会话', async () => {
  let finish: (res: Response) => void = () => {}
  let delay = false
  let hidden = false
  const restores = vi.fn(() => true)
  const fetchMock = vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith('/conversations')) return json([saved, created])
    if (url.includes('/c1?')) {
      if (delay) return new Promise<Response>(resolve => { finish = resolve })
      return json({ ...saved, turns: [{ ...history, status: hidden ? 'source_unavailable' : history.status }] })
    }
    if (url.includes('/c2?')) return json({ ...created, turns: [] })
    expect(JSON.parse(String(init.body))).toMatchObject({ question: '它呢', conversation_id: 'c1' })
    return new Response(frame('start', { request_id: 'r' })
      + frame('status', { stage: 'resolving', retrieval_question: '重试间隔呢', turn_id: 't2', scope_changed: true })
      + frame('done', { status: 'needs_clarification', answer: '请指定参数', citation_ids: [] }))
  })
  vi.stubGlobal('fetch', fetchMock)
  const wrapper = mount(ChatPanel, { props: { ...props, restoreScope: restores } })
  await flushPromises()
  await click(wrapper, saved.title)
  expect(restores).toHaveBeenCalledWith(saved.scope)
  await wrapper.get('[data-citation="E1"]').trigger('click')
  expect(wrapper.emitted('source')?.at(-1)?.[0]).toEqual(cite)
  await wrapper.get('#question').setValue('它呢'); await wrapper.get('.question-form').trigger('submit'); await flushPromises()
  expect(wrapper.text()).toContain('检索问题：重试间隔呢')
  expect(wrapper.text()).toContain('本轮范围已变更')
  hidden = true
  await wrapper.setProps({ invalidation: 1 }); await flushPromises()
  expect(wrapper.find('[data-citation]').exists()).toBe(false)
  expect(wrapper.text()).not.toContain('曾经的回答')
  delay = true
  await wrapper.setProps({ invalidation: 2 }); await flushPromises()
  await click(wrapper, created.title)
  finish(json({ ...saved, turns: [history] }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧版重试间隔')
  wrapper.unmount()
})

it('关闭自动提取后仍可通过本人接口添加、纠正、删除个人记忆', async () => {
  const calls: string[] = []
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const body = init.body ? JSON.parse(String(init.body)) : {}
    calls.push((init.method ?? 'GET') + ' ' + url)
    if (!init.method) return json({ auto_enabled: true, items: [] })
    if (url.endsWith('settings')) return json({ auto_enabled: body.auto_enabled })
    if (init.method === 'DELETE') return new Response(null, { status: 204 })
    return json({ id: 'm1', source: 'explicit', content: body.content })
  }))
  const wrapper = mount(MemoryPanel, { props: { client } })
  await flushPromises()
  await click(wrapper, '自动提取：已开启')
  expect(wrapper.text()).toContain('自动提取：已关闭')
  await wrapper.get('input').setValue('使用 Windows')
  await wrapper.get('form').trigger('submit'); await flushPromises()
  await click(wrapper, '纠正')
  await wrapper.get('input').setValue('使用 Linux')
  await wrapper.get('form').trigger('submit'); await flushPromises()
  expect(wrapper.text()).toContain('使用 Linux')
  await click(wrapper, '删除记忆')
  expect(wrapper.text()).not.toContain('使用 Linux')
  expect(calls).toEqual(['GET /api/memories', 'PATCH /api/memories/settings', 'POST /api/memories', 'PATCH /api/memories/m1', 'DELETE /api/memories/m1'])
  wrapper.unmount()
})

it('同库无引用轮次分别显示当轮产品版本、未知版本及项目和文档类型筛选', async () => {
  const options = [
    { product_version: '1.0', project_tag: '网关', document_types: ['pdf', 'markdown'] },
    { product_version: '2.0' },
    { unknown_version: true },
    {},
  ]
  const turns = options.map((filters, index) => ({
    ...history, id: 'turn-' + index, question: '请说明超时', answer: '无依据', status: 'insufficient_evidence', citations: [],
    scope: { knowledge_base_ids: ['kb'], task: 'qa', generation_ids: [], product_versions: [], options: filters },
  }))
  vi.stubGlobal('fetch', vi.fn(async (url: string) =>
    url.endsWith('/conversations') ? json([saved]) : json({ ...saved, turns })))
  const wrapper = mount(ChatPanel, { props })
  await flushPromises()
  await click(wrapper, saved.title)
  const details = wrapper.findAll('.history-turn .request-detail').map(detail => detail.text())
  expect(details[0]).toContain('产品版本：1.0')
  expect(details[0]).toContain('项目标签：网关')
  expect(details[0]).toContain('文档类型：PDF、MARKDOWN')
  expect(details[1]).toContain('产品版本：2.0')
  expect(details[1]).not.toContain('网关')
  expect(details[2]).toContain('产品版本：仅未知版本')
  expect(details[3]).toContain('产品版本：不限')
  wrapper.unmount()
})
