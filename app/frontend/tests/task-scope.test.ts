import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import ChatPanel from '../src/components/ChatPanel.vue'
import App from '../src/App.vue'
import LoginPanel from '../src/components/LoginPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())
const props = { client: new ApiClient('alice', () => undefined), scope: { ids: ['A'], names: { A: 'A' } }, invalidation: 0 }
function source(id: string, version = 'v2', state = 'current') {
  return { document_id: 'd' + id, generation_id: id, filename: id + '.txt', product_version: version, chunk_count: 1, state }
}
it('版本组跨目录分页完整选择，比较和摘要均发送明确的代次，可处理超预算澄清', async () => {
  const requests: object[] = []
  const first = [source('first', 'v1', 'historical'), ...Array.from({ length: 99 }, (_, i) => source(String(i)))]
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.includes('offset=0&')) return Response.json(first)
    if (url.includes('offset=100&')) return Response.json([source('last', 'v1')])
    requests.push(JSON.parse(String(init.body)))
    return new Response('event: done\ndata: {"status":"needs_clarification","answer":"请缩小范围","citation_ids":[]}\n\n')
  }))
  const wrapper = mount(ChatPanel, { props, global: { stubs: { ConversationPanel: true } } })
  await wrapper.get('.temporary-toggle').trigger('click')
  const task = wrapper.get('[aria-label="任务类型"]')
  await task.setValue('compare'); await flushPromises()
  await wrapper.get('textarea').setValue('比较重试步骤')
  const send = () => wrapper.get('.question-form button')
  expect(send().attributes('disabled')).toBeDefined()
  await wrapper.findAll('button').find(b => b.text() === '版本 v1')!.trigger('click')
  expect(wrapper.text()).toContain('已选 2 项')
  expect(send().attributes('disabled')).toBeUndefined()
  await wrapper.get('.question-form').trigger('submit'); await flushPromises()
  expect(requests[0]).toEqual({ question: '比较重试步骤', knowledge_base_ids: ['A'], task: 'compare', generation_ids: ['first', 'last'] })
  expect(wrapper.text()).toContain('请缩小范围')
  await task.setValue('summary'); await flushPromises()
  await wrapper.get('.scope-choices input').setValue(true)
  await wrapper.get('.question-form').trigger('submit'); await flushPromises()
  expect(requests[1]).toMatchObject({ task: 'summary', generation_ids: ['first'] })
  await wrapper.findAll('button').find(b => b.text() === '版本 v2')!.trigger('click')
  expect(send().attributes('disabled')).toBeDefined()
  wrapper.unmount()
})

it('跨库比较按库标明同名资料，版本组提交两个库的明确代次', async () => {
  const scope = { ids: ['A', 'B'], names: { A: '服务端', B: '客户端' } }
  const submit = vi.fn()
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.includes('/comparison-sources')) {
      const id = url.includes('/A/') ? 'A' : 'B'
      return Response.json([{ ...source(id), knowledge_base_id: id, filename: '参数.md' }])
    }
    submit(JSON.parse(String(init.body)))
    return new Response('event: done\ndata: {"status":"answered","answer":"参数不同","citation_ids":[]}\n\n')
  }))
  const wrapper = mount(ChatPanel, { props: { ...props, scope }, global: { stubs: { ConversationPanel: true } } })
  await wrapper.get('.temporary-toggle').trigger('click')
  await wrapper.get('[aria-label="任务类型"]').setValue('compare')
  await flushPromises()
  const choices = wrapper.get('.scope-choices')
  expect(choices.text()).toContain('服务端 · 参数.md')
  expect(choices.text()).toContain('客户端 · 参数.md')
  await choices.get('button').trigger('click')
  await wrapper.get('#question').setValue('有什么不同？')
  await wrapper.get('.question-form').trigger('submit')
  await flushPromises()
  expect(submit).toHaveBeenCalledWith(expect.objectContaining({
    knowledge_base_ids: ['A', 'B'], task: 'compare', generation_ids: ['A', 'B'],
  }))
  wrapper.unmount()
})

it('切换知识库时取消旧目录请求并清空旧范围', async () => {
  let finish: (res: Response) => void = () => {}
  let signal: AbortSignal | undefined
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.includes('/A/')) {
      signal = init.signal as AbortSignal
      return new Promise<Response>(resolve => { finish = resolve })
    }
    return Response.json([source('B文档')])
  }))
  const wrapper = mount(ChatPanel, { props, global: { stubs: { ConversationPanel: true } } })
  await wrapper.get('[aria-label="任务类型"]').setValue('summary')
  await flushPromises()
  await wrapper.setProps({ scope: { ids: ['B'], names: { B: 'B' } } })
  expect(signal?.aborted).toBe(true)
  await wrapper.get('[aria-label="任务类型"]').setValue('summary')
  await flushPromises()
  finish(Response.json([source('A旧文档')]))
  await flushPromises()
  expect(wrapper.text()).not.toContain('A旧文档')
  expect(wrapper.text()).toContain('B文档')
  expect(wrapper.text()).toContain('已选 0 项')
  wrapper.unmount()
})

it('注销后旧账号的记忆响应到达时不会出现在新账号界面', async () => {
  let finish: (res: Response) => void = () => {}
  let abandoned: AbortSignal | undefined
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.endsWith('/auth/me')) return new Response(null, { status: 401 })
    if (url.endsWith('/conversations')) return Response.json([])
    if (url.endsWith('/memories')) {
      if (new Headers(init.headers).get('X-Zhiju-Account') === 'alice') {
        abandoned = init.signal as AbortSignal
        return new Promise<Response>(resolve => { finish = resolve })
      }
      return Response.json({ auto_enabled: false, items: [] })
    }
    return Response.json({ status: 'ok' })
  }))
  const wrapper = mount(App, { global: { stubs: { KnowledgePanel: true, LoginPanel: true, RetrievalPanel: true, SourcePanel: true } } })
  const button = (name: string) => wrapper.findAll('button').find(b => b.text() === name)!
  const login = async (id: string) => {
    await flushPromises()
    wrapper.getComponent(LoginPanel).vm.$emit('login', { id, username: id, is_admin: false })
    await flushPromises()
    await button('个人记忆').trigger('click'); await flushPromises()
  }
  await login('alice')
  await button('退出').trigger('click'); await flushPromises()
  await login('bob')
  expect(abandoned?.aborted).toBe(true)
  finish(Response.json({ auto_enabled: true, items: [{ id: 'm', source: 'auto', content: '旧账号私有偏好' }] }))
  await flushPromises()
  expect(wrapper.text()).not.toContain('旧账号私有偏好')
  expect(wrapper.text()).toContain('自动提取：已关闭')
  wrapper.unmount()
})

it('恢复会话同步侧栏、检索筛选和文档版本，原库不可访问时阻止误发至其他库', async () => {
  const post = vi.fn()
  const scoped = { id: 'scopeChat', title: '版本摘要', scope: {
    knowledge_base_ids: ['B'], task: 'summary', product_versions: ['v1'], options: { product_version: 'v1', document_types: ['markdown', 'pdf'] },
  } }
  const archived = { id: 'archived', title: '已归档库', scope: { knowledge_base_ids: ['B', 'archived'], task: 'qa' } }
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (url.includes('/knowledge-bases?')) return Response.json(['A', 'B'].map(id => ({ id, name: id, status: 'active' })))
    if (url.endsWith('/auth/me')) return Response.json({ id: 'a', username: 'a', is_admin: false })
    if (url.endsWith('/conversations')) return Response.json([scoped, archived])
    if (url.includes('/conversations/')) return Response.json({ ...(url.includes('archived') ? archived : scoped), turns: [] })
    if (url.includes('comparison-sources')) return Response.json([source('target', 'v1')])
    if (url.endsWith('/chat/stream')) {
      post(JSON.parse(String(init.body)))
      return new Response('event: done\ndata: {"status":"answered","answer":"摘要","citation_ids":[]}\n\n')
    }
    return Response.json(url.endsWith('/health') ? { status: 'ok' } : [])
  }))
  const wrapper = mount(App, { global: { stubs: { LoginPanel: true, SourcePanel: true } } })
  await flushPromises()
  const conversation = (title: string) => wrapper.findAll('.knowledge-panel button').find(b => b.text() === title)!
  await conversation('版本摘要').trigger('click'); await flushPromises()
  expect((wrapper.get('#knowledge-scope').element as HTMLSelectElement).value).toBe('B')
  expect((wrapper.get('[aria-label="产品版本筛选"]').element as HTMLInputElement).value).toBe('v1')
  expect(wrapper.text()).toContain('已选 1 项')
  await wrapper.get('#question').setValue('请总结')
  await wrapper.get('.question-form').trigger('submit'); await flushPromises()
  expect(post).toHaveBeenCalledWith({ question: '请总结', knowledge_base_ids: ['B'], conversation_id: 'scopeChat', task: 'summary', generation_ids: ['target'] })
  await conversation('已归档库').trigger('click'); await flushPromises()
  expect(wrapper.text()).toContain('原知识库范围已不可用')
  expect(wrapper.get('#question').attributes('disabled')).toBeDefined()
  wrapper.unmount()
})
