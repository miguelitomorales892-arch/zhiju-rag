<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
const props = defineProps<{ client: ApiClient }>()
type Options = Record<string, string | number | boolean | null>
interface Configuration {
  version: string
  options: Options
  history: { id: number; created_at: string; options: Options }[]
  services: Record<string, { host: string | null; configured: boolean }>
  limits: Record<string, number>
}
const config = ref<Configuration | null>(null),
  options = ref<Options>({}),
  busy = ref(false),
  error = ref(''),
  notice = ref('')
const lifecycle = new AbortController(),
  signal = lifecycle.signal
const models = [
  { key: 'llm_model', label: '回答模型' },
  { key: 'embedding_model', label: 'Embedding 模型' },
  { key: 'rerank_model', label: '重排模型' },
]
const numbers = [
  { key: 'embedding_dimensions', label: '向量维度', min: 1, max: 4096 },
  { key: 'llm_timeout_seconds', label: '回答超时（秒）', min: 1, max: 300 },
  {
    key: 'embedding_timeout_seconds',
    label: 'Embedding 超时（秒）',
    min: 1,
    max: 120,
  },
  { key: 'rerank_timeout_seconds', label: '重排超时（秒）', min: 1, max: 30 },
  {
    key: 'llm_max_output_tokens',
    label: '最大输出 token',
    min: 128,
    max: 8192,
  },
  { key: 'context_max_tokens', label: '证据 token 预算', min: 128, max: 16384 },
  {
    key: 'context_window_tokens',
    label: '上下文窗口 token',
    min: 2048,
    max: 131072,
  },
  { key: 'rerank_candidate_count', label: '重排候选数量', min: 5, max: 50 },
]
async function action(operation: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await operation()
  } catch (cause) {
    if (!signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (!signal.aborted) busy.value = false
  }
}
function receive(data: Configuration): void {
  if (signal.aborted) return
  config.value = data
  options.value = { ...data.options }
}
async function load(): Promise<void> {
  receive(
    await props.client.json<Configuration>('/operations/models', { signal }),
  )
}
async function save(): Promise<void> {
  receive(
    await props.client.json<Configuration>('/operations/models', {
      method: 'POST',
      signal,
      body: JSON.stringify({
        expected_version: config.value?.version,
        options: options.value,
      }),
    }),
  )
  if (!signal.aborted)
    notice.value =
      '新请求已使用此配置。在途请求继续原配置。更换嵌入模型或维度后，请在“已建立的文档”中按当前配置重建索引。'
}
async function restore(id: number): Promise<void> {
  receive(
    await props.client.json<Configuration>(`/operations/models/${id}/restore`, {
      method: 'POST',
      signal,
      body: JSON.stringify({ expected_version: config.value?.version }),
    }),
  )
  if (!signal.aborted) notice.value = '已恢复为所选参数，并记录新的配置修订。'
}
async function probe(component: string): Promise<void> {
  await props.client.open(
    '/operations/models/test',
    {
      method: 'POST',
      signal,
      body: JSON.stringify({ component, options: options.value }),
    },
    310000,
  )
  if (!signal.aborted)
    notice.value = '连接与基本能力测试通过，费用未知；尚未保存表单修改。'
}
onMounted(() => void action(load))
onBeforeUnmount(() => lifecycle.abort())
</script>
<template>
  <section class="panel" aria-label="模型配置">
    <div class="panel-heading">
      <h2>模型与运行配置</h2>
      <button :disabled="busy" @click="action(load)">刷新配置</button>
    </div>
    <p class="notice">
      问题与命中资料会发送到已配置的模型服务。服务地址和凭据由部署环境提供，页面不读取或修改密钥。
    </p>
    <p v-if="!config && !error" role="status">正在读取配置…</p>
    <template v-if="config">
      <p class="fine-print">
        当前版本 <code>{{ config.version }}</code> · 无自动重试 · 每账号最多 {{ config.limits.per_account }}
        个问答，每个 API 进程最多 {{ config.limits.parallel_answers }} 个。
      </p>
      <div class="service-hosts">
        <span v-for="(service, key) in config.services" :key="key"
          >{{ key }} · {{ service.host || '未配置地址' }} ·
          {{ service.configured ? '凭据已配置' : '缺少凭据' }}</span
        >
      </div>
      <form @submit.prevent="action(save)">
        <fieldset :disabled="busy">
          <legend>默认模型与限额</legend>
          <div class="config-grid">
            <label v-for="field in models" :key="field.key"
              >{{ field.label
              }}<input
                v-model="options[field.key]"
                :aria-label="field.label"
                maxlength="150"
            /></label>
            <label v-for="field in numbers" :key="field.key"
              >{{ field.label
              }}<input
                v-model.number="options[field.key]"
                type="number"
                :min="field.min"
                :max="field.max"
                :aria-label="field.label"
                required
            /></label>
          </div>
          <label class="check"
            ><input
              v-model="options.rerank_enabled"
              type="checkbox"
            />启用重排</label
          ><label class="check"
            ><input
              v-model="options.context_expand_enabled"
              type="checkbox"
            />扩展相邻上下文</label
          >
          <button class="primary">保存为默认配置</button>
        </fieldset>
      </form>
      <p class="fine-print">
        测试连接会发送固定公开短句，可能计费，费用未知；不会发送知识库内容。Embedding
        单批最多 {{ config.limits.embedding_batch }} 段，每段最多 {{ config.limits.embedding_characters }} 字符。
      </p>
      <div class="actions wrap">
        <button
          v-for="(label, key) in {
            llm: '测试回答模型',
            embedding: '测试 Embedding',
            rerank: '测试重排',
          }"
          :key="key"
          :disabled="busy"
          @click="action(() => probe(key))"
        >
          {{ label }}
        </button>
      </div>
      <details>
        <summary>配置历史与回退（最近50项）</summary>
        <p v-if="!config.history.length">尚无页面配置，正在使用环境默认值。</p>
        <ul class="operation-list">
          <li v-for="(row, index) in config.history" :key="row.id">
            <span
              >#{{ row.id }} · {{ new Date(row.created_at).toLocaleString() }} ·
              {{ row.options.llm_model }}</span
            ><button
              :disabled="busy || index === 0"
              @click="action(() => restore(row.id))"
            >
              恢复此配置
            </button>
          </li>
        </ul>
      </details>
    </template>
    <p v-if="busy" role="status">正在处理，请勿重复提交…</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </section>
</template>
