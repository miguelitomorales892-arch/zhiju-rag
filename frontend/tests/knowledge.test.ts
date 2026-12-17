import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import KnowledgePanel from '../src/components/KnowledgePanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('侧栏只列已发布的原文，进入文档管理后仍可打开同一版本', async () => {
  const filename = '技术文档'.repeat(16) + '.pdf'
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.includes('/knowledge-bases?')) return Response.json([{ id: 'kb', name: '技术库', status: 'active' }])
    if (url.endsWith('/documents')) return Response.json([
      { id: 'd1', name: filename, current_generation_id: 'g1' },
      { id: 'd2', name: '准备中.md', current_generation_id: null },
    ])
    return Response.json([])
  })
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: false } })
  await flushPromises()
  const side = wrapper.get('.knowledge-panel')
  expect(side.text()).toContain('已发布文档 1')
  expect(side.text()).not.toContain('准备中.md')
  expect(wrapper.find('.document-workspace').exists()).toBe(false)
  await side.get('button[title]').trigger('click')
  await side.findAll('button').find(button => button.text() === '管理文档')!.trigger('click')
  expect(wrapper.emitted('manage')).toHaveLength(1)
  await wrapper.setProps({ managing: true })
  expect(side.text()).not.toContain(filename)
  const workspace = wrapper.get('.document-workspace')
  expect(workspace.text()).toContain('准备中.md')
  expect(workspace.text()).not.toContain('删除')
  expect(workspace.text()).not.toContain('版本与任务')
  await workspace.get('button[title]').trigger('click')
  const target = { document_id: 'd1', generation_id: 'g1', filename }
  expect(wrapper.emitted('preview')).toEqual([[target], [target]])
  wrapper.unmount()
})

it('管理页显示整库统计，当前页无任务时也按实际进度刷新，汇总失败不影响文档列表', async () => {
  vi.useFakeTimers()
  const stats = vi.fn()
    .mockResolvedValueOnce(Response.json({
      document_count: 8, searchable_count: 7, processing_count: 2, failed_count: 51,
    }))
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.includes('/knowledge-bases?')) return Response.json([{ id: 'kb', name: '技术库', status: 'active' }])
    if (url.endsWith('/kb/stats')) return stats()
    if (url.endsWith('/kb/documents')) return Response.json([{ id: 'd', name: '保留.md', current_generation_id: 'g' }])
    return Response.json([])
  })
  const wrapper = mount(KnowledgePanel, {
    props: { client: new ApiClient('test', () => undefined), admin: false },
  })
  try {
    await flushPromises()
    expect(stats).not.toHaveBeenCalled()
    await wrapper.setProps({ managing: true })
    await flushPromises()
    const totals = wrapper.get('[aria-label="知识库统计"]')
    expect(totals.findAll('dd').map(item => item.text())).toEqual(['8', '7', '2', '51'])
    expect(totals.text()).toContain('我的失败任务')
    await vi.advanceTimersByTimeAsync(3000)
    expect(wrapper.text()).toContain('统计暂不可用')
    expect(wrapper.get('#library-documents').text()).toContain('保留.md')
  } finally {
    wrapper.unmount()
  }
})

it('管理员没有可用库时也能新建知识库', async () => {
  let created = false
  const library = { id: 'new', name: '项目手册', status: 'active' }
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (init.method === 'POST') {
      created = true
      return Response.json(library)
    }
    return Response.json(created && url.includes('/knowledge-bases?') ? [library] : [])
  })
  const wrapper = mount(KnowledgePanel, {
    props: { client: new ApiClient('test', () => undefined), admin: true, managing: true },
  })
  await flushPromises()
  await wrapper.get('input[aria-label="新知识库名称"]').setValue(library.name)
  await wrapper.get('.create-library').trigger('submit')
  await flushPromises()
  expect(wrapper.get('#knowledge-scope').text()).toBe(library.name)
  expect(wrapper.find('input[type=file]').exists()).toBe(true)
  wrapper.unmount()
})

it('后台暂停轮询，返回立即刷新，解析和索引中每 3 秒刷新，空闲时降至每 30 秒', async () => {
  vi.useFakeTimers()
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  let status = 'processing'
  const uploads = vi.fn(() => [{ id: 'u', original_name: '指南.md', status }])
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.includes('/knowledge-bases?')) return Response.json([{ id: 'kb', name: '资料库', status: 'active' }])
    if (url.includes('/uploads?')) return Response.json(uploads())
    if (url.endsWith('/index-generations') && status === 'parsed')
      return Response.json([{ id: 'g', upload_id: 'u', status: 'building' }])
    return Response.json([])
  })
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true, managing: true } })
  try {
    await flushPromises()
    await wrapper.get('[aria-controls="upload-records"]').trigger('click')
    expect(wrapper.text()).toContain('解析中')
    status = 'parsed'
    await vi.advanceTimersByTimeAsync(3000)
    expect(wrapper.text()).toContain('索引构建中')
    status = 'pending'
    await vi.advanceTimersByTimeAsync(3000)
    expect(uploads).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(29999)
    expect(uploads).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(1)
    expect(uploads).toHaveBeenCalledTimes(4)
    hidden.mockReturnValue(true)
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(60000)
    expect(uploads).toHaveBeenCalledTimes(4)
    hidden.mockReturnValue(false)
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(uploads).toHaveBeenCalledTimes(5)
    await wrapper.setProps({ paused: true })
    await vi.advanceTimersByTimeAsync(60000)
    expect(uploads).toHaveBeenCalledTimes(5)
    await wrapper.setProps({ paused: false })
    await flushPromises()
    expect(uploads).toHaveBeenCalledTimes(6)
  } finally {
    wrapper.unmount()
  }
})

it('慢请求不堆积，切换知识库后丢弃迟到的状态，卸载时清除轮询', async () => {
  vi.useFakeTimers()
  let finish!: (response: Response) => void
  const slow = new Promise<Response>(resolve => { finish = resolve })
  const reads = vi.fn((id: string, _signal: AbortSignal) =>
    id === 'old' ? slow : Response.json([{ id: 'new', original_name: '新文件.md', status: 'queued' }]))
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.includes('/knowledge-bases?'))
      return Response.json(['old', 'new'].map(id => ({ id, name: id, status: 'active' })))
    if (url.includes('/uploads?')) return reads(url.includes('/old/') ? 'old' : 'new', init.signal!)
    return Response.json([])
  })
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: false, managing: true } })
  await flushPromises()
  await vi.advanceTimersByTimeAsync(60000)
  expect(reads).toHaveBeenCalledTimes(1)
  await wrapper.get('#knowledge-scope').setValue('new')
  await flushPromises()
  await wrapper.get('[aria-controls="upload-records"]').trigger('click')
  expect(reads.mock.calls[0][1].aborted).toBe(true)
  finish(Response.json([{ id: 'old', original_name: '旧文件.md', status: 'queued' }]))
  await flushPromises()
  expect(wrapper.text()).toContain('新文件.md')
  expect(wrapper.text()).not.toContain('旧文件.md')
  wrapper.unmount()
  await vi.advanceTimersByTimeAsync(60000)
  expect(reads).toHaveBeenCalledTimes(2)
})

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
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true, managing: true } })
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
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true, managing: true } })
  await flushPromises()
  await wrapper.get('[aria-controls="generation-records"]').trigger('click')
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
  const wrapper = mount(KnowledgePanel, { props: { client: new ApiClient('test', () => undefined), admin: true, managing: true } })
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
    props: { client: new ApiClient('test', () => undefined), admin: true, managing: true },
  })
  await flushPromises()
  await wrapper.get('[aria-controls="upload-records"]').trigger('click')
  expect(wrapper.text()).toContain('批准并入库')
  expect(wrapper.text()).toContain('已就绪，可提问')
  expect(wrapper.emitted('select')?.[0]?.[0]).toEqual({ ids: ['kb'], names: { kb: '技术库' } })
  wrapper.unmount()
})

it('批准时指定更新目标，自动入库期间不再显示手工索引按钮', async () => {
  const writes: string[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (init.method === 'POST') {
      writes.push(url)
      expect(JSON.parse(String(init.body))).toEqual({
        decision: 'approve', document_id: 'doc', product_version: 'v2',
      })
      return Response.json({})
    }
    if (url.includes('/knowledge-bases?')) return Response.json([{ id: 'kb', name: '技术库', status: 'active' }])
    if (url.endsWith('/documents')) return Response.json([{ id: 'doc', name: '手册.md', current_generation_id: 'v1' }])
    if (url.includes('/uploads?')) return Response.json([{
      id: 'u', original_name: '手册.md', status: writes.length ? 'parsed' : 'pending',
      auto_index_pending: writes.length > 0,
    }])
    return Response.json([])
  })
  const wrapper = mount(KnowledgePanel, {
    props: { client: new ApiClient('test', () => undefined), admin: true, managing: true },
  })
  await flushPromises()
  await wrapper.get('[aria-controls="upload-records"]').trigger('click')
  await wrapper.get('[aria-label="手册.md索引目标"]').setValue('doc')
  await wrapper.get('[aria-label="手册.md产品版本"]').setValue(' v2 ')
  await wrapper.get('.upload-row button.primary').trigger('click')
  await flushPromises()
  expect(writes).toHaveLength(1)
  expect(writes[0]).toMatch(/\/uploads\/u\/review$/)
  expect(wrapper.text()).toContain('等待自动入库')
  expect(wrapper.text()).not.toContain('建立索引')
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
    props: { client: new ApiClient('test', () => undefined), admin: false, managing: true },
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
  expect(wrapper.text()).not.toContain('批准并入库')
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
    props: { client: new ApiClient('test', () => undefined), admin: true, managing: true },
  })
  await flushPromises()
  await wrapper.get('[aria-controls="upload-records"]').trigger('click')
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
