<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import ExecutionSummary from './ExecutionSummary.vue'
import { stateLabel } from '../api/knowledge'
const props = defineProps<{ client: ApiClient }>()
interface Trace {
  id: string
  created_at: string
  details: Record<string, unknown>
}
interface Feedback {
  id: string
  trace_id: string
  category: string
  comment: string
  status: string
  details: Record<string, unknown>
}
interface Task {
  id: string
  status: string
  error_code: string | null
  created_at: string
}
interface Summary {
  uploads: Task[]
  indexes: Task[]
  answers: Record<string, number>
  uploads_counts: Record<string, number>
  indexes_counts: Record<string, number>
}
const summary = ref<Summary | null>(null),
  traces = ref<Trace[]>([]),
  feedback = ref<Feedback[]>([]),
  ready = ref<Record<string, string> | null>(null)
const busy = ref(false),
  error = ref(''),
  notice = ref(''),
  traceOffset = ref(0),
  feedbackOffset = ref(0),
  traceSearch = ref(''),
  selected = ref<Trace | null>(null)
const controller = new AbortController(),
  signal = controller.signal
const categories: Record<string, string> = {
  missing: '没找到资料',
  answer: '答案错误',
  citation: '引用错误',
  version: '版本错误',
  other: '其他',
}
const statuses: Record<string, string> = {
  pending: '待处理',
  reviewed: '已核对',
  resolved: '已解决',
}
async function action(fn: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await fn()
  } catch (cause) {
    if (!signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (!signal.aborted) busy.value = false
  }
}
async function load(): Promise<void> {
  const results = await Promise.all([
    props.client.json<Summary>('/operations/summary', { signal }),
    props.client.json<Trace[]>(
      `/operations/traces?offset=${traceOffset.value}&limit=30`,
      { signal },
    ),
    props.client.json<Feedback[]>(
      `/operations/feedback?offset=${feedbackOffset.value}&limit=30`,
      { signal },
    ),
  ])
  if (signal.aborted) return
  ;[summary.value, traces.value, feedback.value] = results
}
async function check(): Promise<void> {
  const result = await props.client.json<Record<string, string>>(
    '/operations/readiness',
    { signal },
  )
  if (!signal.aborted) ready.value = result
}
async function review(id: string, status: string): Promise<void> {
  await props.client.json(`/operations/feedback/${id}`, {
    method: 'PATCH',
    signal,
    body: JSON.stringify({ status }),
  })
  await load()
}
async function cleanup(): Promise<void> {
  const data = await props.client.json<{ deleted: number }>(
    '/operations/history',
    { method: 'DELETE', signal },
  )
  await load()
  if (!signal.aborted)
    notice.value = `已清理 ${data.deleted} 条到期运行记录及其反馈。`
}
async function find(): Promise<void> {
  selected.value = null
  const data = await props.client.json<Trace>(
    `/operations/traces/${encodeURIComponent(traceSearch.value.trim())}`,
    { signal },
  )
  if (!signal.aborted) selected.value = data
}
async function page(kind: 'trace' | 'feedback', delta: number): Promise<void> {
  if (kind === 'trace') traceOffset.value += delta
  else feedbackOffset.value += delta
  await load()
}
onMounted(() => void action(load))
onBeforeUnmount(() => controller.abort())
</script>
<template>
  <section class="panel" aria-label="运行与反馈">
    <div class="panel-heading">
      <h2>运行与反馈</h2>
      <button :disabled="busy" @click="action(load)">刷新记录</button>
    </div>
    <p class="fine-print">
      运行元数据和反馈可查看30天；过期后不可读取，可清理存储。费用未知，不代表免费。管理员只能看到运行统计及用户主动提交的意见。
    </p>
    <div class="actions wrap">
      <button :disabled="busy" @click="action(check)">检查依赖状态</button
      ><button :disabled="busy" @click="action(cleanup)">
        清理30天前的记录
      </button>
    </div>
    <div v-if="ready" role="status" class="notice">
      {{ ready.status === 'ready' ? '存储与队列可连接' : '部分依赖不可用' }} ·
      数据库 {{ ready.database }} · 队列 {{ ready.redis }} · 向量库
      {{ ready.qdrant }}。模型未探测；请在模型配置中显式测试。队列可连接不代表
      worker 正在处理任务。
    </div>
    <template v-if="summary"
      ><div class="metrics-grid">
        <div
          v-for="(counts, label) in {
            问答: summary.answers,
            解析任务: summary.uploads_counts,
            索引任务: summary.indexes_counts,
          }"
          :key="label"
        >
          <h3>{{ label }}</h3>
          <p v-if="!Object.keys(counts).length">暂无记录</p>
          <p v-for="(count, status) in counts" :key="status">
            {{ stateLabel(status) }} <strong>{{ count }}</strong>
          </p>
        </div>
      </div>
      <details>
        <summary>最近入库任务（各30项）</summary>
        <div
          v-for="(tasks, label) in {
            解析: summary.uploads,
            索引: summary.indexes,
          }"
          :key="label"
        >
          <h3>{{ label }}</h3>
          <p v-if="!tasks.length">暂无任务</p>
          <ul class="operation-list">
            <li v-for="task in tasks" :key="task.id">
              <code>{{ task.id }}</code
              ><span
                >{{ stateLabel(task.status) }} ·
                {{ task.error_code ?? '无错误' }}</span
              >
            </li>
          </ul>
        </div>
        <p class="fine-print">
          在资料工作区按相同申请或代次 ID 查看、重试和取消任务。
        </p>
      </details></template
    >
    <h3>回答反馈</h3>
    <p v-if="!feedback.length">暂无反馈。</p>
    <div v-for="item in feedback" :key="item.id" class="feedback-item">
      <h4>{{ categories[item.category] }} · {{ statuses[item.status] }}</h4>
      <p>{{ item.comment || '未填写补充意见' }}</p>
      <code>{{ item.trace_id }}</code>
      <details>
        <summary>关联运行配置</summary>
        <ExecutionSummary :details="item.details" />
      </details>
      <div class="actions wrap">
        <button
          :disabled="busy"
          @click="action(() => review(item.id, 'reviewed'))"
        >
          标记已核对</button
        ><button
          :disabled="busy"
          @click="action(() => review(item.id, 'resolved'))"
        >
          标记已解决
        </button>
      </div>
    </div>
    <div class="actions">
      <button
        :disabled="busy || feedbackOffset === 0"
        @click="action(() => page('feedback', -30))"
      >
        反馈上一页</button
      ><button
        :disabled="busy || feedback.length < 30"
        @click="action(() => page('feedback', 30))"
      >
        反馈下一页
      </button>
    </div>
    <h3>执行记录</h3>
    <form class="actions wrap" @submit.prevent="action(find)">
      <label
        >请求 ID<input
          v-model="traceSearch"
          placeholder="粘贴回答或错误中的请求 ID"
          required
          maxlength="36" /></label
      ><button :disabled="busy">定位执行</button>
    </form>
    <ExecutionSummary v-if="selected" :details="selected.details" />
    <p v-if="!traces.length">暂无执行记录。</p>
    <details v-for="trace in traces" :key="trace.id">
      <summary>
        {{ new Date(trace.created_at).toLocaleString() }} ·
        {{ trace.details.status }} · {{ trace.id }}
      </summary>
      <ExecutionSummary :details="trace.details" />
    </details>
    <div class="actions">
      <button
        :disabled="busy || traceOffset === 0"
        @click="action(() => page('trace', -30))"
      >
        执行上一页</button
      ><button
        :disabled="busy || traces.length < 30"
        @click="action(() => page('trace', 30))"
      >
        执行下一页
      </button>
    </div>
    <p v-if="busy" role="status">正在处理…</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
  </section>
</template>
