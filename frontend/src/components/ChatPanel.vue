<script setup lang="ts">
import { activeFilterCount, type SearchOptions } from '../api/retrieval'
import { scopeLabel, sourceLabel, type LibraryScope } from '../api/knowledge'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, ApiError, errorMessage } from '../api/client'
import { ask, readDeepProgress, totalReservedTokens, type Citation, type DeepProgress } from '../api/chat'
import DeepSearchTrace from './DeepSearchTrace.vue'
import FeedbackForm from './FeedbackForm.vue'
import ExecutionSummary from './ExecutionSummary.vue'
import ConversationPanel from './ConversationPanel.vue'
import MemoryPanel from './MemoryPanel.vue'
import TaskScope from './TaskScope.vue'
import { emptyRange, statusLabels, type Conversation, type SavedScope } from '../api/conversations'
import { clickedCitation, renderAnswer } from '../api/markdown'
const props = defineProps<{
  client: ApiClient
  sidebar?: HTMLElement | null
  scope: LibraryScope
  invalidation: number
  restoreScope?: (scope: SavedScope) => boolean
  searchOptions?: SearchOptions
}>()
const emit = defineEmits<{ source: [citation: Citation]; clear: []; filters: []; manage: [] }>()
// 空白新对话和临时问答都没有 ID，只有前者会在首次发送时创建会话。
const temporary = ref(false)
const showMemories = ref(false)
const conversation = ref<Conversation>()
const conversationId = computed(() => conversation.value?.id ?? '')
const range = ref(emptyRange())
const rangeReady = ref(true)
const selectedGenerations = ref<string[]>([])
function setRangeReady(ready: boolean, ids: string[]): void {
  rangeReady.value = ready
  selectedGenerations.value = ids
}
const historyRevision = ref(0)
// 同一会话可跨库。归档其他库只需复核历史，无需停止当前问答。
function refreshHistory(): void {
  historyRevision.value++
}
const scopeNotice = ref('')
const liveTurn = ref('')
const rewritten = ref('')
let restoring = false
const question = ref('')
const input = ref<HTMLTextAreaElement>()
const filterCount = computed(() => activeFilterCount(props.searchOptions))
const examples = [
  '部署这个项目需要准备哪些环境和配置？',
  '接口请求超时，应该按什么顺序排查？',
  '升级到新版本时，哪些配置需要调整？',
]
const submitted = ref('')
const submittedOptions = ref<SearchOptions>()
const answer = ref('')
const citations = ref<Citation[]>([])
const validIds = ref<string[]>([])
const state = ref('idle')
const resultStatus = ref('')
const error = ref('')
const retrievalNotice = ref('')
const deepProgress = ref<DeepProgress | null>(null)
const deepTimedOut = ref(false)
const requestId = ref('')
const elapsed = ref(0)
const firstTextMs = ref<number>()
const execution = ref<Record<string, unknown> | null>(null)
let active: AbortController | undefined
const stages: Record<string, string> = {
  creating: '正在创建对话',
  resolving: '正在整理会话上下文',
  retrieving: '正在查找证据',
  deep_search: '正在深入检索',
  generating: '正在生成回答',
}
const busy = computed(() => Object.hasOwn(stages, state.value))
function focusQuestion(): void {
  input.value?.focus()
}
function useQuery(query: string): boolean {
  if (busy.value || !props.scope.ids.length) return false
  if (question.value.trim() && question.value !== submitted.value && question.value !== query &&
      !window.confirm('用检索词替换当前未发送的问题？')) return false
  if (range.value.task !== 'qa') range.value = emptyRange()
  question.value = query
  return true
}
defineExpose({ refreshHistory, focusQuestion, useQuery, busy })
const progress = computed(() => {
  if (answer.value) return '正在接收回答'
  if (state.value === 'generating' && citations.value.length)
    return `已找到 ${citations.value.length} 条证据，正在生成回答`
  return stages[state.value]
})
const submitLabel = computed(() => {
  if (!submitted.value) return '发送问题'
  if (state.value === 'error' || state.value === 'cancelled') return '重新发送'
  return conversationId.value ? '继续提问' : '发送问题'
})
// 计时从提交持续到终态，切换检索阶段不重置，取消或卸载时由 Vue 清理。
watch(busy, (running, _, onCleanup) => {
  if (!running) return
  const started = performance.now()
  elapsed.value = 0
  const update = () => { elapsed.value = performance.now() - started }
  const timer = window.setInterval(update, 200)
  onCleanup(() => {
    window.clearInterval(timer)
    update()
  })
}, { flush: 'sync' })
const cited = computed(() =>
  citations.value.filter((item) => validIds.value.includes(item.id)),
)
const rendered = computed(() =>
  renderAnswer(answer.value, state.value === 'done' ? validIds.value : []),
)
const labels: Record<string, string> = {
  ...statusLabels,
  ...stages,
  idle: '准备就绪',
  generating: '正在生成 · 待校验',
  done: '已完成',
  cancelled: '已停止 · 回答未完成',
  error: '失败 · 回答未完成',
}
function choose(item?: Conversation): void {
  clearTurn()
  scopeNotice.value = ''
  temporary.value = false
  conversation.value = item
  const scope = item?.scope
  restoring = true
  range.value = emptyRange()
  void nextTick().then(() => {
    restoring = false
    if (!item) focusQuestion()
  })
  if (!scope?.knowledge_base_ids?.length) return
  const restored = props.restoreScope ? props.restoreScope(scope)
    : scope.knowledge_base_ids.join() === props.scope.ids.join()
  if (!restored) {
    scopeNotice.value = '原知识库范围已不可用。请选择可用知识库后再继续。'
    return
  }
  const task = scope.task ?? 'qa'
  range.value = {
    task, deep_search: task === 'qa' && scope.deep_search === true,
    generation_ids: scope.generation_ids ?? [], product_versions: scope.product_versions ?? [],
  }
  scopeNotice.value = '已恢复该会话上次使用的范围。'
}
function toggleTemporary(): void {
  // 切换模式保留尚未发送的输入，不带入上一轮的回答和会话 ID。
  if (question.value === submitted.value) question.value = ''
  reset()
  scopeNotice.value = ''
  conversation.value = undefined
  temporary.value = !temporary.value
  focusQuestion()
}
async function createConversation(text: string, signal: AbortSignal): Promise<Conversation> {
  const line = text.replace(/[\s\x00-\x1f\x7f]+/gu, ' ').trim()
  const title = Array.from(line).slice(0, 32).join('') || '新对话'
  const item = await props.client.json<Conversation>('/conversations', {
    method: 'POST', body: JSON.stringify({ title }), signal,
  })
  if (!item.id) throw new Error('创建对话失败，请重新发送。')
  return item
}
function stop(): void {
  active?.abort()
  if (busy.value) state.value = 'cancelled'
  deepProgress.value = null
  deepTimedOut.value = false
  citations.value = []
  validIds.value = []
  emit('clear')
}
function reset(): void {
  stop()
  execution.value = null
  answer.value = ''
  submitted.value = ''
  requestId.value = ''
  firstTextMs.value = undefined
  rewritten.value = ''
  liveTurn.value = ''
  error.value = ''
  retrievalNotice.value = ''
  state.value = 'idle'
  resultStatus.value = ''
}
function clearTurn(): void {
  reset()
  question.value = ''
}
async function submit(): Promise<void> {
  if (busy.value || !rangeReady.value || !props.scope.ids.length || !question.value.trim()) return
  reset()
  scopeNotice.value = ''
  const controller = new AbortController()
  active = controller
  const sentAt = performance.now()
  state.value = 'retrieving'
  submitted.value = question.value
  submittedOptions.value = range.value.task === 'qa' ? props.searchOptions : undefined
  requestId.value = ''
  try {
    if (!temporary.value && !conversationId.value) {
      state.value = 'creating'
      const item = await createConversation(submitted.value, controller.signal)
      if (active !== controller || controller.signal.aborted) return
      conversation.value = item
      state.value = 'retrieving'
    }
    for await (const event of ask(
      props.client,
      submitted.value,
      props.scope.ids,
      controller.signal,
      submittedOptions.value,
      {
        ...(conversationId.value ? { conversation_id: conversationId.value } : {}),
        ...(range.value.deep_search ? { deep_search: true } : {}),
        ...(range.value.task === 'qa' ? {} : { task: range.value.task, generation_ids: selectedGenerations.value }),
      },
    )) {
      if (active !== controller || controller.signal.aborted) break
      if (event.event === 'start')
        requestId.value = String(event.data.request_id ?? '')
      if (event.event === 'status') {
        const stage = String(event.data.stage)
        if (Object.hasOwn(stages, stage)) state.value = stage
        if (event.data.stage === 'deep_search' && range.value.deep_search)
          deepProgress.value = readDeepProgress(event.data)
        if (event.data.stage === 'resolving') {
          rewritten.value = String(event.data.retrieval_question ?? '')
          liveTurn.value = String(event.data.turn_id ?? '')
          if (event.data.scope_changed) scopeNotice.value = '本轮范围已变更，将按新范围检索。'
        }
      }
      if (event.event === 'evidence' && Array.isArray(event.data.citations)) {
        citations.value = event.data.citations as Citation[]
        retrievalNotice.value = String(event.data.rerank_status ?? '').startsWith('fallback_')
          ? '重排暂不可用，已使用原检索顺序。' : ''
      }
      if (event.event === 'delta') {
        if (typeof event.data.text !== 'string')
          throw new Error('回答文本格式无效')
        answer.value += event.data.text
      }
      if (event.event === 'done') {
        execution.value = event.data.execution && typeof event.data.execution === 'object' ? event.data.execution as Record<string,unknown> : null
        if (
          typeof event.data.answer !== 'string' ||
          !Array.isArray(event.data.citation_ids)
        )
          throw new Error('回答完成事件无效')
        if (deepProgress.value && event.data.reserved_tokens !== undefined)
          deepProgress.value.reservedTokens = totalReservedTokens(event.data.reserved_tokens)
        answer.value = event.data.answer
        validIds.value = event.data.citation_ids.filter(
          (id): id is string =>
            typeof id === 'string' &&
            citations.value.some((item) => item.id === id),
        )
        resultStatus.value = String(event.data.status)
        state.value = 'done'
        // 普通问答成功后留空给下一个问题。需要补充条件、失败或停止时仍可直接改写。
        if (conversationId.value || resultStatus.value === 'answered') question.value = ''
      }
      // 只记录浏览器收到正文的时刻，状态和证据不算。整段返回时正文可能仅在 done 中。
      if (firstTextMs.value === undefined && answer.value.trim())
        firstTextMs.value = performance.now() - sentAt
      if (event.event === 'error') {
        if (event.data.clear_evidence || event.data.code === 'session_expired') {
          clearTurn()
          refreshHistory()
        }
        state.value = 'error'
        error.value = String(event.data.message ?? '回答未完成')
        validIds.value = []
        // 超时时仅保留服务端明确授权展示的部分证据；它们不构成已校验的回答引用。
        deepTimedOut.value = !!range.value.deep_search && event.data.code === 'deep_timeout' && event.data.clear_evidence === false
        if (!deepTimedOut.value) deepProgress.value = null
        if (event.data.code === 'session_expired') props.client.sessionExpired()
      }
    }
  } catch (cause) {
    if (active === controller && !controller.signal.aborted) {
      if (state.value !== 'creating' && cause instanceof ApiError && [401, 403, 404].includes(cause.status)) clearTurn()
      state.value = 'error'
      error.value = errorMessage(cause)
      deepProgress.value = null
      deepTimedOut.value = false
      validIds.value = []
    }
  } finally {
    if (active === controller) active = undefined
  }
}
function clickCitation(event: MouseEvent): void {
  const citation = clickedCitation(event, cited.value)
  if (citation) emit('source', citation)
}
watch(() => props.scope.ids, (ids, previous) => {
  // 增减附加库时可以继续编辑草稿，但旧范围的回答与在途请求必须清除。
  if (ids[0] !== previous[0] || question.value === submitted.value) question.value = ''
  reset()
  if (!restoring) {
    if (range.value.task !== 'qa') range.value = emptyRange()
    scopeNotice.value = ids.length && previous.length ? '知识库已变更，将按新范围检索。' : ''
  }
  refreshHistory()
})
watch(() => props.searchOptions, (_, previous) => {
  // 独立检索的筛选只影响下一次问答，不中断已经提交的请求或抹掉已有结果。
  if (previous && !restoring && range.value.task === 'qa')
    scopeNotice.value = '筛选条件已变更，下次提问时生效。'
})
watch(range, () => {
  // 临时问答切换任务后可用同一个问题重查，不覆盖已输入的新问题。
  if (temporary.value && !question.value) question.value = submitted.value
  reset()
  if (!restoring) scopeNotice.value = ''
})
watch(
  () => props.invalidation,
  () => {
    // 同库资料更新会使旧答案失效，用户另外输入的草稿仍可编辑。
    if (question.value === submitted.value) question.value = ''
    reset()
    refreshHistory()
    error.value = '来源已更新或不可用，请重新提问。'
  },
)
onBeforeUnmount(() => active?.abort())
</script>

<template>
  <section class="chat-panel" aria-label="依据问答">
    <div class="chat-heading">
      <div>
        <h1>知识问答</h1>
        <p v-if="scope.ids.length" class="muted">当前范围：<strong>{{ scopeLabel(scope) }}</strong></p>
      </div>
      <div class="chat-tools">
        <button class="temporary-toggle" :aria-pressed="temporary" :disabled="busy" @click="toggleTemporary">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path stroke-dasharray="3 4" d="M21 11a9 9 0 0 1-9 9 10 10 0 0 1-4-.9L3 21l1.5-5A9 9 0 1 1 21 11Z"/><path d="M12 7v5l3 1.5"/></svg>
          {{ temporary ? '退出临时问答' : '临时问答' }}
        </button>
        <button :aria-expanded="showMemories" @click="showMemories = !showMemories">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16l-7-4-7 4Z"/></svg>
          个人记忆
        </button>
      </div>
    </div>
    <MemoryPanel v-if="showMemories" :client="client"/>
    <ConversationPanel :client="client" :sidebar="sidebar" :selected="conversation" :live-turn="liveTurn" :scope="scope"
      :completed="state === 'done'" :revision="historyRevision"
      @select="choose" @source="emit('source', $event)" @unavailable="clearTurn"/>
    <p v-if="!scope.ids.length" class="notice">
      请先选择知识库。
      <button class="text-button" @click="emit('manage')">打开文档管理</button>
    </p>
    <div v-if="submitted" class="conversation" :class="{ comparison: range.task === 'compare' }">
      <div class="question-bubble">{{ submitted }}</div>
      <DeepSearchTrace v-if="deepProgress || deepTimedOut" :progress="deepProgress" :citations="citations"
        :scope="scope" :options="submittedOptions" :timed-out="deepTimedOut" />
      <div v-if="answer || resultStatus" class="answer-label">
        <span>知据</span>
        {{ resultStatus ? labels[resultStatus] ?? '结果状态未知' : '回答尚未完成' }}
      </div>
      <p v-if="resultStatus === 'citation_invalid'" class="notice">
        部分引用无效或缺失，请勿直接采信；仅有效引用可以打开。
      </p>
      <article
        class="answer-body"
        @click="clickCitation"
        v-html="rendered"
      ></article>
      <p v-if="busy" class="chat-progress">
        <span>{{ progress }}</span>
        <span role="timer" aria-label="本轮用时">{{ (elapsed / 1000).toFixed(1) }} 秒</span>
      </p>
      <div v-if="state === 'done' && cited.length" class="source-chips" aria-label="引用来源">
        <button
          v-for="item in cited"
          :key="item.id"
          @click="emit('source', item)"
        >
          <strong>{{ item.id }}</strong> {{ sourceLabel(scope, item) }} · {{ item.start_line }}–{{
            item.end_line
          }}
          行
        </button>
      </div>
      <p v-if="!busy" class="fine-print" role="status">
        {{ labels[state === 'done' && resultStatus === 'search_incomplete' ? resultStatus : state] }} · 用时 {{ (elapsed / 1000).toFixed(1) }} 秒
        <button v-if="temporary && !question && state === 'done'" class="text-button edit-question"
          type="button" @click="question = submitted; focusQuestion()">修改原问题</button>
      </p>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="retrievalNotice" class="fine-print" role="status">{{ retrievalNotice }}</p>
    <div class="question-tools">
      <TaskScope v-model="range" :client="client" :scope="scope" :invalidation="invalidation" @ready="setRangeReady">
        <button v-if="range.task === 'qa'" type="button" class="filter-link" :class="{ applied: filterCount }" @click="emit('filters')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18l-7 8v5l-4 2v-7Z"/></svg>
          检索筛选{{ filterCount ? ' · ' + filterCount : '' }}
        </button>
      </TaskScope>
    </div>
    <p v-if="scopeNotice" class="fine-print" role="status">{{ scopeNotice }}</p>
    <form class="question-form" @submit.prevent="submit">
      <textarea
        ref="input"
        id="question"
        aria-label="你的问题"
        v-model="question"
        @keydown.ctrl.enter.prevent="!$event.isComposing && submit()"
        @keydown.meta.enter.prevent="!$event.isComposing && submit()"
        maxlength="4096"
        rows="3"
        :placeholder="!scope.ids.length ? '选择知识库后就能提问' : conversationId ? '继续提问，或补充上一个问题的细节…' : '输入问题，例如：服务启动失败时，先检查哪些配置？'"
        :disabled="busy || !scope.ids.length"
        required
      ></textarea>
      <div class="composer-footer">
        <span class="fine-print">{{ temporary ? '临时问答' : '连续对话' }}</span>
        <span v-if="!busy" class="shortcut">Ctrl / ⌘ + Enter</span>
        <button v-if="busy" type="button" class="secondary" @click="stop">
          停止生成</button
        ><button
          v-else
          class="primary"
          :disabled="!rangeReady || !scope.ids.length || !question.trim()"
        >
          {{ submitLabel }}
          <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M12 20V4m-7 7 7-7 7 7"/></svg>
        </button>
      </div>
    </form>
    <p class="chat-privacy">
      <span>{{ temporary ? '仅本次提问，不保存到历史对话。' : '对话自动保存，可随时追问。' }}</span>
      <span v-if="range.task === 'qa'">{{ temporary ? '问题和相关资料会发送到 DeepSeek。' : '问题、相关记忆和资料会发送到 DeepSeek。' }}</span>
    </p>
    <div v-if="scope.ids.length && !submitted && !conversationId && !question && range.task === 'qa'" class="example-questions">
      <h2>试试这样问</h2>
      <button v-for="example in examples" :key="example" type="button" @click="question = example; focusQuestion()">
        {{ example }}
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 18 18 6M7 6h11v11"/></svg>
      </button>
    </div>
    <FeedbackForm v-if="requestId && ['done','error','cancelled'].includes(state)" :client="client" :trace-id="requestId"/>
    <details v-if="requestId" class="request-detail">
      <summary>请求信息</summary>
      <code>{{ requestId }}</code>
      <p v-if="firstTextMs !== undefined">浏览器收到首段正文用时 {{ (firstTextMs / 1000).toFixed(2) }} 秒</p>
      <ExecutionSummary v-if="execution" :details="execution"/>
      <template v-if="rewritten"><p>原问题：{{ submitted }}</p><p>检索问题：{{ rewritten }}</p></template>
    </details>
  </section>
</template>

<style scoped>
.chat-progress {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  font-size: 13px;
  color: #365f4d;
}
.chat-progress::before {
  content: '';
  flex: 0 0 0.5rem;
  height: 0.5rem;
  border-radius: 50%;
  background: #528361;
}
.chat-progress [role="timer"] {
  margin-left: auto;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
</style>
