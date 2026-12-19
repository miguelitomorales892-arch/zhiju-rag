<script setup lang="ts">
import HistoryFeedback from './HistoryFeedback.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { Citation } from '../api/chat'
import { scopeLabel, sourceLabel, type LibraryScope } from '../api/knowledge'
import { clickedCitation, renderAnswer } from '../api/markdown'
import { statusLabels, type Conversation, type Turn } from '../api/conversations'

const props = defineProps<{
  client: ApiClient
  scope: LibraryScope
  sidebar?: HTMLElement | null
  selected?: Conversation
  completed: boolean
  revision: number
  liveTurn: string
}>()
const emit = defineEmits<{ select: [item?: Conversation]; source: [citation: Citation]; unavailable: [] }>()
const list = ref<Conversation[]>([])
const turns = ref<Turn[]>([])
const history = ref<HTMLElement>()
const title = ref('')
const expanded = ref(false)
const editing = ref(false)
const offset = ref(0)
const older = ref(false)
const error = ref('')
const historyError = ref('')
const busy = ref(false)
const loading = ref(false)
const lifecycle = new AbortController()
const signal = lifecycle.signal
const moreConversations = ref(false)
const id = computed(() => props.selected?.id ?? '')
const current = computed(() => list.value.find(c => c.id === id.value))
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
  // 首屏列表可能晚于首问创建返回，保留已在本页创建或更新的对话。
  const known = new Set(list.value.map(item => item.id))
  list.value.push(...items.filter(item => !known.has(item.id)))
  moreConversations.value = items.length === 50
}
function choose(item?: Conversation): void {
  expanded.value = false
  editing.value = false
  if (item && item.id === id.value) return
  emit('select', item)
}
function toggleEditing(): void {
  title.value = current.value?.title ?? ''
  editing.value = !editing.value
}
async function rename(): Promise<void> {
  const updated = await props.client.json<Conversation>('/conversations/' + encodeURIComponent(id.value), {
    method: 'PATCH', signal, body: JSON.stringify({ title: title.value.trim() }),
  })
  if (signal.aborted) return
  list.value = [updated, ...list.value.filter(c => c.id !== updated.id)]
  editing.value = false
}
async function remove(): Promise<void> {
  if (!window.confirm('删除会话及其历史消息？')) return
  const removed = id.value
  await props.client.open('/conversations/' + encodeURIComponent(removed), { method: 'DELETE', signal })
  if (signal.aborted) return
  list.value = list.value.filter(c => c.id !== removed)
  if (id.value === removed) choose()
}
// 每次切换、授权失效和新轮结束均重新通过明细接口校验历史来源。
let reading: AbortController | undefined
async function readHistory(mode: 'open' | 'recheck' | 'completed' | 'older'): Promise<void> {
  reading?.abort()
  const controller = new AbortController()
  reading = controller
  // 追问完成时原位换入最新消息，避免长对话瞬间清空导致滚动跳回页首。
  if (mode === 'open' || mode === 'recheck') {
    turns.value = []
    offset.value = 0
    older.value = false
  }
  historyError.value = ''
  loading.value = !!id.value && mode !== 'completed'
  if (!id.value) return
  try {
    const start = mode === 'older' ? offset.value : 0
    const item = await props.client.json<Conversation & { turns: Turn[] }>(
      `/conversations/${encodeURIComponent(id.value)}?offset=${start}&limit=50`, { signal: controller.signal },
    )
    if (controller.signal.aborted) return
    const summary = { id: item.id, scope: item.scope, title: item.title }
    if (mode === 'completed') list.value = [summary, ...list.value.filter(c => c.id !== item.id)]
    else list.value = list.value.map(c => c.id === item.id ? summary : c)
    turns.value = mode === 'older'
      ? [...new Map([...item.turns, ...turns.value].map(turn => [turn.id, turn])).values()]
      : item.turns
    if (item.turns.some(turn => turn.id === props.liveTurn && turn.status === 'source_unavailable')) emit('unavailable')
    offset.value = start + item.turns.length
    older.value = item.turns.length === 50
    if (mode === 'open' && item.turns.length > 1) {
      await nextTick()
      if (!controller.signal.aborted) history.value?.lastElementChild?.scrollIntoView?.({ block: 'start' })
    }
  } catch (cause) {
    if (controller.signal.aborted) return
    if (mode === 'completed') turns.value = []
    historyError.value = errorMessage(cause)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}
watch([id, () => props.revision], ([selectedId], [previousId]) => {
  if (selectedId !== previousId) editing.value = false
  // 新创建的会话还没有历史消息，首轮完成时再读回检索范围与引用。
  if (props.selected && !current.value) {
    list.value.unshift(props.selected)
    return
  }
  void readHistory(selectedId !== previousId ? 'open' : 'recheck')
})
watch(() => props.completed, done => { if (done && id.value) void readHistory('completed') })
onMounted(() => void action(load))
onBeforeUnmount(() => { lifecycle.abort(); reading?.abort() })
</script>
<template>
  <Teleport :to="sidebar ?? 'body'" :disabled="!sidebar">
    <section class="conversation-nav" aria-label="我的会话">
      <div class="nav-actions">
        <button class="new-chat" @click="choose()">
          <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>新对话
        </button>
        <button class="history-toggle" :aria-expanded="expanded" @click="expanded = !expanded">
          历史对话<svg aria-hidden="true" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>
        </button>
      </div>
      <div class="history-list" :class="{ expanded }">
        <h3>历史对话</h3>
        <p v-if="!list.length && !error" class="fine-print">{{ busy ? '正在读取…' : '发送第一条消息后，对话会显示在这里。' }}</p>
        <div v-for="item in list" :key="item.id" class="history-row" :class="{ active: item.id === id }">
          <button class="history-title" :aria-current="item.id === id" :title="item.title" @click="choose(item)">
            {{ item.title }}
          </button>
          <button v-if="item.id === id" class="history-actions" aria-label="管理当前对话" title="管理当前对话"
            :aria-expanded="editing" @click="toggleEditing">···</button>
          <form v-if="item.id === id && editing" class="edit-title" @submit.prevent="action(rename)">
            <input v-model="title" aria-label="会话名称" maxlength="100" @keydown.esc="editing = false">
            <button class="text-button" :disabled="busy || !title.trim() || title.trim() === item.title">重命名</button>
            <button type="button" class="text-button danger" :disabled="busy" @click="action(remove)">删除会话</button>
          </form>
        </div>
        <button v-if="moreConversations" class="text-button" :disabled="busy" @click="action(() => load(true))">更多会话</button>
        <p v-if="error" class="error" role="alert">{{ error }} <button @click="action(load)">刷新会话列表</button></p>
      </div>
    </section>
  </Teleport>
  <section v-if="id" ref="history" aria-label="历史消息">
    <p v-if="loading" class="fine-print" role="status">正在读取历史…</p>
    <p v-if="historyError" class="error" role="alert">{{ historyError }} <button @click="readHistory('recheck')">重读历史</button></p>
    <button v-if="older" :disabled="loading" @click="readHistory('older')">查看更早消息</button>
    <p v-if="visible.length" class="fine-print">历史回答依据当时的资料，打开引用可重新核对来源。</p>
    <div v-for="turn in visible" :key="turn.id" class="history-turn" :class="{ comparison: turn.scope.task === 'compare' }">
      <p class="question-bubble">{{ turn.question }}</p><p class="answer-label">{{ statusLabels[turn.status] ?? turn.status }}</p>
      <template v-if="turn.status !== 'source_unavailable'">
        <article class="answer-body" @click="openHistoryCitation($event, turn)" v-html="renderAnswer(turn.answer, turn.citations.map(c => c.id))"></article>
        <HistoryFeedback :key="turn.id" :client="client" :turn-id="turn.id"/>
        <div class="source-chips"><button v-for="cite in turn.citations.filter(c => turn.answer.includes('[' + c.id + ']'))" :key="cite.id" @click="emit('source', cite)">
          [{{ cite.id }}] {{ sourceLabel(scope, cite) }} · {{ cite.product_version ?? '未知版本' }} · 第 {{ cite.start_line }}–{{ cite.end_line }} 行
        </button></div>
      </template>
      <details class="request-detail"><summary>本轮检索信息</summary><p>原问题：{{ turn.question }}</p>
        <p>检索问题：{{ turn.retrieval_question || '未执行' }}</p>
        <p>知识库：{{ scopeLabel(scope, turn.scope.knowledge_base_ids ?? []) || '未记录' }} · 任务：{{ turn.scope.deep_search ? '深入检索' : turn.scope.task ?? 'qa' }}</p>
        <template v-if="!turn.scope.task || turn.scope.task === 'qa'">
          <p>产品版本：{{ turn.scope.options?.unknown_version ? '仅未知版本' : turn.scope.options?.product_version || '不限' }}</p>
          <p>项目标签：{{ turn.scope.options?.project_tag || '不限' }}</p>
          <p>文档类型：{{ turn.scope.options?.document_types?.map(type => type.toUpperCase()).join('、') || '不限' }}</p>
        </template>
        <p v-if="turn.scope.generation_ids?.length">代次：{{ turn.scope.generation_ids.join('、') }}</p>
        <p v-if="turn.scope.product_versions?.length">版本：{{ turn.scope.product_versions.join('、') }}</p>
      </details>
    </div>
  </section>
</template>

<style scoped>
.history-turn { scroll-margin-top: calc(var(--head) + 18px); }
.conversation-nav { margin-top: 18px; }
.nav-actions { display: flex; gap: 10px; }
.nav-actions button {
  flex: 1; display: flex; align-items: center; justify-content: center; gap: 8px;
  font-weight: 500; padding-block: 10px;
}
.nav-actions svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; }
.new-chat { border-color: #bad4c9; color: var(--accent); }
.nav-actions .history-toggle { display: none; }
.history-list { margin: 22px -6px 0; padding-inline: 2px; max-height: 40dvh; overflow-y: auto; scrollbar-width: thin; }
.history-list h3 { margin: 0 4px 9px; font-size: 14px; }
.history-list p { margin: 8px 4px 0; }
.history-row { display: flex; align-items: center; flex-wrap: wrap; border-radius: 8px; }
.history-row:hover { background: #eaf1ed; }
.history-row.active { background: #dfeee7; }
.history-row button { border: 0; background: transparent; outline-offset: -2px; }
.history-title {
  flex: 1; padding: 10px 8px; text-align: left; color: var(--ink);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.active .history-title { font-weight: 600; color: var(--accent); }
.history-actions { font-weight: 700; letter-spacing: 1px; padding: 8px 10px; }
.history-actions:hover, .history-actions[aria-expanded=true] { background: #cfe5da; }
.edit-title { flex: 0 0 100%; min-width: 0; padding: 0 6px 5px; }
.edit-title input { margin-bottom: 4px; }
.edit-title .danger { float: right; }
@media (max-width: 760px) {
  .conversation-nav { margin-top: 10px; }
  .nav-actions .history-toggle { display: flex; }
  .history-toggle[aria-expanded=true] svg { transform: rotate(180deg); }
  .history-list { margin-top: 8px; max-height: 32dvh; }
  .history-list:not(.expanded), .history-list h3 { display: none; }
}
</style>
