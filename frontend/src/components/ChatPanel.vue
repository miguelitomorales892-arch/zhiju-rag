<script setup lang="ts">
import type { SearchOptions } from '../api/retrieval'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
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
  knowledgeBase: string
  libraryName: string
  invalidation: number
  restoreScope?: (scope: SavedScope) => boolean
  searchOptions?: SearchOptions
}>()
const emit = defineEmits<{ source: [citation: Citation]; clear: [] }>()
const showConversations = ref(false)
const showMemories = ref(false)
const conversationId = ref('')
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
defineExpose({ refreshHistory })
const scopeNotice = ref('')
const liveTurn = ref('')
const rewritten = ref('')
let restoring = false
const question = ref('')
const submitted = ref('')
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
const elapsed = ref<number | null>(null)
const execution = ref<Record<string, unknown> | null>(null)
let active: AbortController | undefined
const busy = computed(() => ['retrieving', 'generating'].includes(state.value))
const cited = computed(() =>
  citations.value.filter((item) => validIds.value.includes(item.id)),
)
const rendered = computed(() =>
  renderAnswer(answer.value, state.value === 'done' ? validIds.value : []),
)
const labels: Record<string, string> = {
  ...statusLabels,
  idle: '准备就绪',
  retrieving: '正在查找证据',
  generating: '正在生成 · 待校验',
  done: '已完成',
  cancelled: '已停止 · 回答未完成',
  error: '失败 · 回答未完成',
}
function choose(item?: Conversation): void {
  reset()
  question.value = ''
  scopeNotice.value = ''
  conversationId.value = item?.id ?? ''
  const scope = item?.scope
  restoring = true
  range.value = emptyRange()
  void nextTick().then(() => { restoring = false })
  if (!scope?.knowledge_base_ids?.length) return
  const restored = props.restoreScope ? props.restoreScope(scope) : scope.knowledge_base_ids[0] === props.knowledgeBase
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
function toggleConversations(): void {
  showConversations.value = !showConversations.value
  if (!showConversations.value && conversationId.value) choose()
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
  rewritten.value = ''
  liveTurn.value = ''
  error.value = ''
  retrievalNotice.value = ''
  state.value = 'idle'
  resultStatus.value = ''
}
async function submit(): Promise<void> {
  if (busy.value || !rangeReady.value || !props.knowledgeBase || !question.value.trim()) return
  reset()
  const controller = new AbortController()
  active = controller
  state.value = 'retrieving'
  submitted.value = question.value
  if (conversationId.value) question.value = ''
  elapsed.value = null
  requestId.value = ''
  try {
    for await (const event of ask(
      props.client,
      submitted.value,
      props.knowledgeBase,
      controller.signal,
      range.value.task === 'qa' ? props.searchOptions : undefined,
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
        state.value = ['resolving', 'retrieving', 'deep_search'].includes(String(event.data.stage)) ? 'retrieving' : 'generating'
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
        if (conversationId.value) refreshHistory()
        const timings = event.data.timings as { total_ms?: number } | undefined
        elapsed.value =
          typeof timings?.total_ms === 'number' ? timings.total_ms : null
      }
      if (event.event === 'error') {
        state.value = 'error'
        error.value = String(event.data.message ?? '回答未完成')
        validIds.value = []
        // 超时时仅保留服务端明确授权展示的部分证据；它们不构成已校验的回答引用。
        deepTimedOut.value = !!range.value.deep_search && event.data.code === 'deep_timeout' && event.data.clear_evidence === false
        if (!deepTimedOut.value) deepProgress.value = null
        if (event.data.clear_evidence) {
          citations.value = []
          answer.value = ''
          refreshHistory()
          emit('clear')
        }
        if (event.data.code === 'session_expired') props.client.sessionExpired()
      }
    }
  } catch (cause) {
    if (active === controller && !controller.signal.aborted) {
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
watch(() => props.knowledgeBase, (kb, old) => {
  reset()
  question.value = ''
  if (!restoring) {
    if (range.value.task !== 'qa') range.value = emptyRange()
    if (kb && old) scopeNotice.value = '知识库已变更，将按新范围检索。'
  }
  refreshHistory()
})
watch([() => props.searchOptions, range], () => {
  reset()
  if (!restoring)
    scopeNotice.value = '筛选条件或任务范围已变更，将按当前选择执行。'
})
watch(
  () => props.invalidation,
  () => {
    reset()
    refreshHistory()
    error.value = '来源已更新或不可用，请重新提问。'
  },
)
onBeforeUnmount(() => active?.abort())
</script>

<template>
  <section class="panel chat-panel" aria-label="依据问答">
    <div class="panel-heading">
      <span class="eyebrow">02 / 依据问答</span
      ><span class="status-pill" role="status">{{ labels[state === 'done' && resultStatus === 'search_incomplete' ? resultStatus : state] }}</span>
    </div>
    <h2>向你的资料提问</h2>
    <p class="muted">
      {{
        libraryName ? `当前范围：${libraryName}` : '先从左侧选择一个知识库。'
      }}
    </p>
    <p class="notice">{{ conversationId ? '已选择持久会话。提问、回答和所选范围将保存在此会话，可使用本人的相关记忆。' : '临时单轮问答。新建或选择会话后才保存问答、使用个人记忆。' }}</p>
    <div class="actions wrap chat-tools">
      <button :aria-expanded="showConversations" @click="toggleConversations">{{ showConversations ? '收起并返回单轮' : '我的会话' }}</button>
      <button :aria-expanded="showMemories" @click="showMemories = !showMemories">个人记忆</button>
    </div>
    <MemoryPanel v-if="showMemories" :client="client"/>
    <ConversationPanel v-if="showConversations" :client="client" :id="conversationId" :live-turn="liveTurn"
      :revision="historyRevision" @select="choose" @source="emit('source', $event)" @unavailable="reset"/>
    <TaskScope v-model="range" :client="client" :knowledge-base="knowledgeBase" :invalidation="invalidation" @ready="setRangeReady"/>
    <p v-if="scopeNotice" class="fine-print" role="status">{{ scopeNotice }}</p>
    <div v-if="!submitted && !conversationId" class="chat-empty">
      <div class="quote-mark">“</div>
      <h3>好的答案，有迹可循。</h3>
      <p>
        询问配置、操作步骤或版本说明。<br />回答中的引用可以直接打开原文核对。
      </p>
    </div>
    <div v-else-if="submitted" class="conversation" :class="{ comparison: range.task === 'compare' }">
      <div class="question-bubble">{{ submitted }}</div>
      <DeepSearchTrace v-if="deepProgress || deepTimedOut" :progress="deepProgress" :citations="citations"
        :library-name="libraryName" :options="searchOptions" :timed-out="deepTimedOut" />
      <p v-if="resultStatus" class="answer-label">
        {{ labels[resultStatus] ?? '结果状态未知' }}
      </p>
      <p v-if="resultStatus === 'citation_invalid'" class="notice">
        部分引用无效或缺失，请勿直接采信；仅有效引用可以打开。
      </p>
      <article
        class="answer-body"
        @click="clickCitation"
        v-html="rendered"
      ></article>
      <p v-if="busy && !answer" class="muted">正在处理你的问题…</p>
      <div v-if="state === 'done' && cited.length" class="source-chips">
        <button
          v-for="item in cited"
          :key="item.id"
          @click="emit('source', item)"
        >
          [{{ item.id }}] {{ item.filename }} · {{ item.start_line }}–{{
            item.end_line
          }}
          行
        </button>
      </div>
      <p v-if="elapsed !== null" class="fine-print">
        用时 {{ (elapsed / 1000).toFixed(1) }} 秒
      </p>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="retrievalNotice" class="fine-print" role="status">{{ retrievalNotice }}</p>
    <form class="question-form" @submit.prevent="submit">
      <label for="question">你的问题</label
      ><textarea
        id="question"
        v-model="question"
        maxlength="4096"
        rows="3"
        placeholder="例如：如何配置重试间隔？"
        :disabled="busy || !knowledgeBase"
        required
      ></textarea>
      <div class="composer-footer">
        <span class="fine-print">{{ range.task !== 'qa' ? '按已选代次核对文档内容。' : conversationId ? '生成时会向 DeepSeek 发送本轮问题、相关记忆与资料。' : '问题与检索到的资料将发送到 DeepSeek。' }}</span
        ><button v-if="busy" type="button" class="secondary" @click="stop">
          停止生成</button
        ><button
          v-else
          class="primary"
          :disabled="!rangeReady || !knowledgeBase || !question.trim()"
        >
          {{ conversationId && submitted ? '继续提问' : submitted ? '重新提问' : '发送问题' }}
          <span aria-hidden="true">↗</span>
        </button>
      </div>
    </form>
    <p class="fine-print">
      {{ conversationId ? '本轮将保存到当前会话，可结合历史问题理解追问。' : '当前为单轮问答，每次提问独立检索。' }}
    </p>
    <FeedbackForm v-if="requestId && ['done','error','cancelled'].includes(state)" :client="client" :trace-id="requestId"/>
    <details v-if="requestId" class="request-detail">
      <summary>请求信息</summary>
      <code>{{ requestId }}</code>
      <ExecutionSummary v-if="execution" :details="execution"/>
      <template v-if="rewritten"><p>原问题：{{ submitted }}</p><p>检索问题：{{ rewritten }}</p></template>
    </details>
  </section>
</template>
