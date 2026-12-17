import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import KnowledgePanel from '../src/components/KnowledgePanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())

it('跨页加载知识库后再过滤归档项，第二页的已发布文档可按原件和版本重建', async () => {
  const archived = Array.from({ length: 100 }, (_, i) => ({ id: String(i), name: '旧库', status: 'archived' }))
  const current = { id: 'published-id', upload_id: 'source', document_id: 'doc', status: 'published', product_version: 'v2' }
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (url.includes('/knowledge-bases?offset=0')) return Response.json(archived)
    if (url.includes('/knowledge-bases?offset=100')) return Response.json([{ id: 'kb', name: '资料库', status: 'active' }])
    if (url.endsWith('/kb/documents')) return Response.json([{ id: 'doc', name: '指南', current_generation_id: current.id }])
    if (url.endsWith('/index-generations/published-id')) return Response.json(current)
    if (init.method === 'POST') return Response.json(current)
    return Response.json([])
  })
  vi.stubGlobal('fetch', fetcher)
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true } })
  await flushPromises()
  expect(wrapper.get('#knowledge-scope').text()).toBe('资料库')
  await wrapper.findAll('button').find(button => button.text() === '按当前配置重建')!.trigger('click')
  await flushPromises()
  const [path, request] = fetcher.mock.calls.find(([, init]) => init.method === 'POST')!
  expect(path).toBe('/api/uploads/source/index')
  expect(JSON.parse(String(request.body))).toEqual({ document_id: 'doc', product_version: 'v2' })
  expect(wrapper.text()).toContain('无需重建')
  wrapper.unmount()
})

it('维护者回退发送当前代次条件，并可取消候选、看到清理失败', async () => {
  const fetcher = vi.fn((url: string, init: RequestInit) => {
    let data: object = []
    if (init.method === 'POST') data = {}
    else if (url.includes('/knowledge-bases?')) data = [{ id: 'kb', name: '技术库', status: 'active' }]
    else if (url.endsWith('/documents')) data = [{ id: 'doc', name: 'guide.md', current_generation_id: 'current' }]
    else if (url.endsWith('/index-generations')) data = [
      { id: 'old', document_id: 'doc', upload_id: 'u1', status: 'retired', product_version: '1.0' },
      { id: 'next', document_id: 'doc', upload_id: 'u2', status: 'building' },
      { id: 'gone', document_id: 'deleted', upload_id: 'u3', status: 'delete_failed', error_code: 'source_cleanup_failed' },
    ]
    return Promise.resolve(new Response(JSON.stringify(data)))
  })
  vi.stubGlobal('fetch', fetcher)
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true } })
  await flushPromises()
  expect(wrapper.text()).toContain('清理失败')
  await wrapper.findAll('button').find(b => b.text() === '回退到此版本')!.trigger('click')
  await flushPromises()
  expect(fetcher.mock.calls.some(([url, init]) => url.endsWith('/old/rollback') && init.body === JSON.stringify({ expected_current_generation_id: 'current' }))).toBe(true)
  expect(wrapper.emitted('changed')).toHaveLength(1)
  await wrapper.findAll('button').find(b => b.text() === '取消索引')!.trigger('click')
  await flushPromises()
  expect(fetcher.mock.calls.some(([url]) => url.endsWith('/next/cancel'))).toBe(true)
  wrapper.unmount()
})

it('删除确认取消时不发送请求', async () => {
  vi.stubGlobal('confirm', vi.fn().mockReturnValue(false))
  const fetcher = vi.fn((url: string) => Promise.resolve(new Response(JSON.stringify(
    url.includes('/knowledge-bases?') ? [{ id: 'kb', name: '技术库', status: 'active' }] :
    url.endsWith('/documents') ? [{ id: 'doc', name: 'guide.md', current_generation_id: 'g' }] : [],
  ))))
  vi.stubGlobal('fetch', fetcher)
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true } })
  await flushPromises()
  await wrapper.findAll('button').find(b => b.text() === '删除')!.trigger('click')
  await flushPromises()
  expect(fetcher.mock.calls.some(([url]) => url.endsWith('/documents/doc'))).toBe(false)
  wrapper.unmount()
})
it('管理员刷新后恢复申请与索引状态，并按 pending 状态显示审批', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      Promise.resolve(
        new Response(
          JSON.stringify(
            url.includes('/knowledge-bases?')
              ? [{ id: 'kb', name: '技术库', status: 'active' }]
              : url.includes('/uploads')
                ? [
                    { id: 'u1', original_name: '待审.md', status: 'pending' },
                    { id: 'u2', original_name: '完成.md', status: 'parsed' },
                  ]
                : url.endsWith('/index-generations')
                  ? [{ id: 'g1', upload_id: 'u2', document_id: 'd1', status: 'published' }]
                  : [],
          ),
        ),
      ),
    ),
  )
  const wrapper = mount(KnowledgePanel, {
    props: { client: new ApiClient('test', () => undefined), admin: true },
  })
  await flushPromises()
  expect(wrapper.text()).toContain('批准解析')
  expect(wrapper.text()).toContain('已就绪，可提问')
  expect(wrapper.emitted('select')?.[0]?.[0]).toBe('kb')
  wrapper.unmount()
})

it('批次部分失败逐项显示，普通成员不显示审批操作', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init: RequestInit) =>
      Promise.resolve(
        new Response(
          JSON.stringify(
            init.method === 'POST'
              ? [
                  { filename: 'a.md', upload: { id: 'u' }, error: null },
                  { filename: 'bad.exe', upload: null, error: '文件格式不支持' },
                ]
              : url.includes('/knowledge-bases?')
                ? [{ id: 'kb', name: '技术库', status: 'active' }]
                : [],
          ),
        ),
      ),
    ),
  )
  const wrapper = mount(KnowledgePanel, {
    props: { client: new ApiClient('test', () => undefined), admin: false },
  })
  await flushPromises()
  const input = wrapper.get('input[type=file]')
  Object.defineProperty(input.element, 'files', {
    value: [new File(['text'], 'a.md'), new File(['bad'], 'bad.exe')],
  })
  await input.trigger('change')
  await flushPromises()
  expect(wrapper.text()).toContain('a.md：已提交')
  expect(wrapper.text()).toContain('bad.exe：文件格式不支持')
  expect(wrapper.text()).not.toContain('批准解析')
  wrapper.unmount()
})

it.each([null, 'unsupported-v0'])('不兼容词法代次 %s 失败后新建代次重建，保留文档与版本', async (lexicalVersion) => {
  const fetcher = vi.fn((url: string, init: RequestInit) => {
    let result: object = []
    if (init.method === 'POST') result = {}
    else if (url.includes('/knowledge-bases?'))
      result = [{ id: 'kb', name: '技术库', status: 'active' }]
    else if (url.includes('/uploads'))
      result = [{ id: 'u1', original_name: '旧版.md', status: 'parsed' }]
    else if (url.endsWith('/index-generations'))
      result = [{
        id: 'g1', upload_id: 'u1', document_id: 'd1', status: 'failed',
        product_version: '1.0', lexical_version: lexicalVersion, requires_lexical_rebuild: true,
      }]
    return Promise.resolve(new Response(JSON.stringify(result)))
  })
  vi.stubGlobal('fetch', fetcher)
  const wrapper = mount(KnowledgePanel, {
    props: { client: new ApiClient('test', () => undefined), admin: true },
  })
  await flushPromises()
  expect(wrapper.findAll('button').some((button) => button.text() === '重试')).toBe(false)
  const rebuild = wrapper.findAll('button').find((button) => button.text() === '重建关键词索引')
  expect(rebuild).toBeDefined()
  await rebuild!.trigger('click')
  await flushPromises()
  expect(fetcher.mock.calls.some(([url, init]) =>
    url.endsWith('/uploads/u1/index') &&
    init.body === JSON.stringify({ document_id: 'd1', product_version: '1.0' }),
  )).toBe(true)
  wrapper.unmount()
})
