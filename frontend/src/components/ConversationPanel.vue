<script setup lang="ts">
import HistoryFeedback from './HistoryFeedback.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { Citation } from '../api/chat'
import { clickedCitation, renderAnswer } from '../api/markdown'
import { statusLabels, type Conversation, type Turn } from '../api/conversations'

const props = defineProps<{ client: ApiClient; id: string; revision: number; liveTurn: string }>()
const emit = defineEmits<{ select: [item?: Conversation]; source: [citation: Citation]; unavailable: [] }>()
const list = ref<Conversation[]>([])
const turns = ref<Turn[]>([])
const title = ref('')
const offset = ref(0)
const older = ref(false)
const error = ref('')
const historyError = ref('')
const busy = ref(false)
const loading = ref(false)
const refresh = ref(0)
const lifecycle = new AbortController()
const signal = lifecycle.signal
const moreConversations = ref(false)
const current = computed(() => list.value.find(c => c.id === props.id))
const visible = computed(() => turns.value.filter(turn => turn.id !== props.liveTurn))
function openHistoryCitation(event: MouseEvent, turn: Turn): void {
  const item = clickedCitation(event, turn.citations)
  if (item) emit('source', item)
}
async function action(fn: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await fn() }
  catch (cause) { if (!signal.aborted) error.value = errorMessage(cause) }
  finally { if (!signal.aborted) busy.value = false }
}
async function load(append = false): Promise<void> {
  const path = append ? '/conversations?offset=' + list.value.length + '&limit=50' : '/conversations'
  const items = await props.client.json<Conversation[]>(path, { signal })
  if (signal.aborted) return
  list.value = append ? [...new Map([...list.value, ...items].map(c => [c.id, c])).values()] : items
  moreConversations.value = items.length === 50
}
function choose(item?: Conversation): void {
  title.value = item?.title ?? ''
  emit('select', item)
}
async function create(): Promise<void> {
  const item = await props.client.json<Conversation>('/conversations', { method: 'POST', signal, body: '{}' })
  if (signal.aborted) return
  list.value = [item, ...list.value]
  choose(item)
}
async function rename(): Promise<void> {
  const updated = await props.client.json<Conversation>('/conversations/' + encodeURIComponent(props.id), {
    method: 'PATCH', signal, body: JSON.stringify({ title: title.value.trim() }),
  })
  if (signal.aborted) return
  list.value = list.value.map(c => c.id === updated.id ? updated : c)
}
async function remove(): Promise<void> {
  if (!window.confirm('删除会话及其历史消息？')) return
  const id = props.id
  await props.client.open('/conversations/' + encodeURIComponent(id), { method: 'DELETE', signal })
  if (signal.aborted) return
  list.value = list.value.filter(c => c.id !== id)
  choose()
}
// 每次切换、授权失效和新轮结束均重新通过明细接口校验历史来源。
let reading: AbortController | undefined
async function readHistory(append = false): Promise<void> {
  reading?.abort()
  const controller = new AbortController()
  reading = controller
  if (!append) {
    turns.value = []
    offset.value = 0
    older.value = false
  }
  historyError.value = ''
  loading.value = !!props.id
  if (!props.id) return
  try {
    const item = await props.client.json<Conversation & { turns: Turn[] }>(
      `/conversations/${encodeURIComponent(props.id)}?offset=${offset.value}&limit=50`, { signal: controller.signal },
    )
    if (controller.signal.aborted) return
    list.value = list.value.map(c => c.id === item.id ? { ...c, scope: item.scope, title: item.title } : c)
    turns.value = [...new Map([...item.turns, ...turns.value].map(turn => [turn.id, turn])).values()]
    if (item.turns.some(turn => turn.id === props.liveTurn && turn.status === 'source_unavailable')) emit('unavailable')
    offset.value += item.turns.length
    older.value = item.turns.length === 50
  } catch (cause) {
    if (!controller.signal.aborted) historyError.value = errorMessage(cause)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}
watch([() => props.id, () => props.revision, refresh], () => void readHistory(), { immediate: true })
onMounted(() => void action(load))
onBeforeUnmount(() => { lifecycle.abort(); reading?.abort() })
</script>
<template>
  <section aria-label="我的会话" class="private-panel">
    <div class="panel-heading"><h3>我的会话</h3><button :disabled="busy" @click="action(create)">新建会话</button></div>
    <label>选择会话<select aria-label="选择会话" :disabled="busy" :value="id"
      @change="choose(list.find(c => c.id === ($event.target as HTMLSelectElement).value))">
      <option value="">临时单轮问答</option>
      <option v-for="c in list" :key="c.id" :value="c.id">{{ c.title }}</option></select>
    </label>
    <button v-if="moreConversations" :disabled="busy" @click="action(() => load(true))">更多会话</button>
    <div v-if="current" class="inline-form">
      <input v-model="title" aria-label="会话名称" maxlength="100">
      <button :disabled="busy || !title.trim() || title.trim() === current.title" @click="action(rename)">重命名</button>
      <button :disabled="busy" @click="action(remove)">删除会话</button>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }} <button @click="action(load)">刷新会话列表</button></p>
    <template v-if="id">
      <p v-if="loading" class="fine-print" role="status">正在读取历史…</p>
      <p v-if="historyError" class="error" role="alert">{{ historyError }} <button @click="refresh++">重读历史</button></p>
      <button v-if="older" :disabled="loading" @click="readHistory(true)">查看更早消息</button>
      <p v-if="visible.length" class="fine-print">历史回答依据当时的资料，打开引用可重新核对来源。</p>
      <div v-for="turn in visible" :key="turn.id" class="history-turn" :class="{ comparison: turn.scope.task === 'compare' }">
        <p class="question-bubble">{{ turn.question }}</p><p class="answer-label">{{ statusLabels[turn.status] ?? turn.status }}</p>
        <template v-if="turn.status !== 'source_unavailable'">
          <article class="answer-body" @click="openHistoryCitation($event, turn)" v-html="renderAnswer(turn.answer, turn.citations.map(c => c.id))"></article>
          <HistoryFeedback :key="turn.id" :client="client" :turn-id="turn.id"/>
          <div class="source-chips"><button v-for="cite in turn.citations.filter(c => turn.answer.includes('[' + c.id + ']'))" :key="cite.id" @click="emit('source', cite)">
            [{{ cite.id }}] {{ cite.filename }} · {{ cite.product_version ?? '未知版本' }} · 第 {{ cite.start_line }}–{{ cite.end_line }} 行
          </button></div>
        </template>
        <details class="request-detail"><summary>本轮检索信息</summary><p>原问题：{{ turn.question }}</p>
          <p>检索问题：{{ turn.retrieval_question || '未执行' }}</p>
          <p>知识库：{{ turn.scope.knowledge_base_ids?.join('、') || '未记录' }} · 任务：{{ turn.scope.deep_search ? '深入检索' : turn.scope.task ?? 'qa' }}</p>
          <template v-if="!turn.scope.task || turn.scope.task === 'qa'">
            <p>产品版本：{{ turn.scope.options?.unknown_version ? '仅未知版本' : turn.scope.options?.product_version || '不限' }}</p>
            <p>项目标签：{{ turn.scope.options?.project_tag || '不限' }}</p>
            <p>文档类型：{{ turn.scope.options?.document_types?.map(type => type.toUpperCase()).join('、') || '不限' }}</p>
          </template>
          <p v-if="turn.scope.generation_ids?.length">代次：{{ turn.scope.generation_ids.join('、') }}</p>
          <p v-if="turn.scope.product_versions?.length">版本：{{ turn.scope.product_versions.join('、') }}</p>
        </details>
      </div>
    </template>
  </section>
</template>
