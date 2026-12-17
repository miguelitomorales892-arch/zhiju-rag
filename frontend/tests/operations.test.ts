import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import FeedbackForm from '../src/components/FeedbackForm.vue'
import ModelConfigPanel from '../src/components/ModelConfigPanel.vue'
import { ApiClient } from '../src/api/client'

afterEach(() => vi.unstubAllGlobals())
it('反馈关联服务端trace并明确人工处理，切换后清除意见', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response('{}'))
  vi.stubGlobal('fetch', fetch)
  const wrapper = mount(FeedbackForm, {
    props: { client: new ApiClient('t', () => undefined), traceId: 'trace-a' },
  })
  await wrapper.get('textarea').setValue('引用有误')
  await wrapper.get('select').setValue('citation')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({
    trace_id: 'trace-a',
    category: 'citation',
    comment: '引用有误',
  })
  expect(wrapper.text()).toContain('人工')
  await wrapper.setProps({ traceId: 'trace-b' })
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe(
    '',
  )
  wrapper.unmount()
})
it('配置展示未知费用，不展示密钥输入，保存携带版本', async () => {
  const payload = {
    version: 'v1',
    options: {
      llm_model: 'answer',
      embedding_model: 'embed',
      rerank_model: 'rank',
      embedding_dimensions: 1024,
      llm_timeout_seconds: 60,
      embedding_timeout_seconds: 30,
      rerank_timeout_seconds: 5,
      llm_max_output_tokens: 1024,
      context_max_tokens: 4096,
      context_window_tokens: 16384,
      rerank_enabled: false,
      context_expand_enabled: false,
      rerank_candidate_count: 20,
    },
    history: [],
    services: {},
    limits: { parallel_answers: 7, per_account: 1, embedding_batch: 10, embedding_characters: 4096 },
  }
  const fetch = vi
    .fn()
    .mockImplementation(() =>
      Promise.resolve(new Response(JSON.stringify(payload))),
    )
  vi.stubGlobal('fetch', fetch)
  const wrapper = mount(ModelConfigPanel, {
    props: { client: new ApiClient('t', () => undefined) },
  })
  await flushPromises()
  expect(wrapper.text()).toContain('费用未知')
  expect(wrapper.text()).toContain('每个 API 进程最多 7 个')
  expect(wrapper.find('input[type=password]').exists()).toBe(false)
  await wrapper.get('[aria-label="回答模型"]').setValue('answer-new')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(JSON.parse(fetch.mock.calls[1][1].body).expected_version).toBe('v1')
  wrapper.unmount()
})
