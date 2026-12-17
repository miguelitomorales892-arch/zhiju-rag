<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { Citation } from '../api/chat'
import { scopeLabel, sourceLabel, type LibraryScope } from '../api/knowledge'
import { activeFilterCount, type SearchOptions, type SearchResponse, type SearchHit } from '../api/retrieval'

const props = defineProps<{
  client: ApiClient
  scope: LibraryScope
  admin: boolean
  invalidation: number
  chatBusy?: boolean
}>()
const emit = defineEmits<{
  options: [value: SearchOptions]
  source: [value: Citation]
  ask: [query: string]
  clear: []
}>()
const mode = ref<'' | 'vector' | 'keyword' | 'hybrid'>('')
const rerank = ref('')
const expandContext = ref('')
const project = ref('')
const version = ref('')
const unknown = ref(false)
const savedTypes = ref<NonNullable<SearchOptions['document_types']>>([])
const type = ref<'' | 'saved' | NonNullable<SearchOptions['document_types']>[number]>('')
const query = ref('')
const debug = ref(false)
const filters = ref<HTMLDetailsElement | null>(null)
const busy = ref(false)
const result = ref<(SearchResponse & { query: string }) | null>(null)
const error = ref('')
let active: AbortController | undefined
const options = computed<SearchOptions>(() => ({
  ...(mode.value ? { mode: mode.value } : {}),
  ...(rerank.value ? { rerank: rerank.value === 'true' } : {}),
  ...(expandContext.value ? { expand_context: expandContext.value === 'true' } : {}),
  ...(project.value.trim() ? { project_tag: project.value.trim() } : {}),
  ...(!unknown.value && version.value.trim()
    ? { product_version: version.value.trim() }
    : {}),
  unknown_version: unknown.value,
  document_types: type.value === 'saved' ? savedTypes.value : type.value ? [type.value] : [],
}))
function restoreOptions(saved: SearchOptions): void {
  mode.value = saved.mode ?? ''
  rerank.value = saved.rerank == null ? '' : String(saved.rerank)
  expandContext.value = saved.expand_context == null ? '' : String(saved.expand_context)
  project.value = saved.project_tag ?? ''
  version.value = saved.product_version ?? ''
  unknown.value = saved.unknown_version ?? false
  savedTypes.value = saved.document_types ?? []
  type.value = savedTypes.value.length > 1 ? 'saved' : savedTypes.value[0] ?? ''
}
const filterCount = computed(() => activeFilterCount(options.value))
function openFilters(): void {
  if (!filters.value) return
  filters.value.open = true
  filters.value.querySelector('summary')?.focus()
}
function resetFilters(): void {
  restoreOptions({})
  debug.value = false
}
defineExpose({ restoreOptions, openFilters })
function reset(): void {
  active?.abort()
  active = undefined
  busy.value = false
  result.value = null
  error.value = ''
}
watch(
  options,
  (value) => {
    reset()
    emit('clear')
    emit('options', value)
  },
  { immediate: true },
)
watch(() => props.scope.ids, (ids, previous) => {
  reset()
  if (ids[0] !== previous[0]) query.value = ''
})
watch(() => props.invalidation, reset)
watch(debug, reset)
async function search(): Promise<void> {
  if (!props.scope.ids.length || !query.value.trim() || busy.value) return
  reset()
  emit('clear')
  const controller = new AbortController()
  // 检索期间仍可编辑输入，转到问答时使用实际提交的检索词。
  const term = query.value
  active = controller
  busy.value = true
  try {
    const response = await props.client.json<SearchResponse>(
      props.admin && debug.value ? '/retrieval/debug' : '/retrieval/search',
      {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          query: term,
          knowledge_base_ids: props.scope.ids,
          options: options.value,
        }),
      },
    )
    if (active === controller && !controller.signal.aborted)
      result.value = { ...response, query: term }
  } catch (cause) {
    if (active === controller && !controller.signal.aborted)
      error.value = errorMessage(cause)
  } finally {
    if (active === controller) {
      busy.value = false
      active = undefined
    }
  }
}
function showSource(hit: SearchHit, index: number): void {
  emit('source', { ...hit, id: `R${index + 1}` })
}
onBeforeUnmount(reset)
</script>

<template>
  <section class="retrieval-panel" aria-labelledby="retrieval-title">
    <h1 id="retrieval-title">资料检索</h1>
    <p class="intro">在已发布的资料中查找原文，不会调用回答模型。</p>
    <p v-if="scope.ids.length > 1" class="hint">当前范围：{{ scopeLabel(scope) }}</p>
    <form class="search-form" role="search" @submit.prevent="search">
      <div class="search-input">
        <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <circle cx="10.5" cy="10.5" r="7.5" />
          <path d="m16 16 5 5" stroke-linecap="round" />
        </svg>
        <input v-model="query" type="search" aria-label="检索问题" maxlength="4096"
          placeholder="输入关键词或问题" required />
      </div>
      <button class="primary" :disabled="busy || !scope.ids.length || !query.trim()">
        {{ busy ? '检索中…' : '检索' }}
      </button>
    </form>

    <div class="filter-bar">
      <details ref="filters">
        <summary>
          筛选条件
          <span>已启用 {{ filterCount }} 项</span>
          <span v-if="admin && debug">诊断已开启</span>
        </summary>
        <div class="filter-grid">
          <label>项目标签
            <input v-model="project" aria-label="项目标签筛选" maxlength="100" placeholder="不限制" />
          </label>
          <label>产品版本
            <input v-model="version" aria-label="产品版本筛选" :disabled="unknown" maxlength="100" placeholder="不限制" />
          </label>
          <label>文档类型
            <select v-model="type" aria-label="文档类型筛选">
              <option value="">全部类型</option>
              <option v-if="savedTypes.length > 1" value="saved">{{ savedTypes.join('、') }}（会话范围）</option>
              <option value="txt">TXT</option>
              <option value="markdown">Markdown</option>
              <option value="pdf">PDF</option>
              <option value="docx">DOCX</option>
              <option value="html">HTML</option>
            </select>
          </label>
          <label>检索方式
            <select v-model="mode" aria-label="检索方式">
              <option value="">服务默认</option>
              <option value="vector">语义检索</option>
              <option value="keyword">关键词检索</option>
              <option value="hybrid">混合检索</option>
            </select>
          </label>
          <label>重排优化
            <select v-model="rerank" aria-label="重排优化">
              <option value="">服务默认</option>
              <option value="true">启用</option>
              <option value="false">关闭</option>
            </select>
          </label>
          <label>补充相邻上下文
            <select v-model="expandContext" aria-label="补充相邻上下文">
              <option value="">服务默认</option>
              <option value="true">启用</option>
              <option value="false">关闭</option>
            </select>
          </label>
        </div>
        <div class="switches">
          <label><input v-model="unknown" type="checkbox" aria-label="仅未知版本" />仅未知版本</label>
          <label v-if="admin"><input v-model="debug" type="checkbox" aria-label="显示检索诊断" />显示检索诊断</label>
        </div>
      </details>
      <button v-if="filterCount || debug" class="reset-filters" type="button" @click="resetFilters">
        重置筛选
      </button>
      <p class="hint">筛选条件也用于下一次依据问答。版本比较和范围摘要使用单独选定的资料。</p>
    </div>

    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-else-if="busy" class="empty" role="status">正在检索资料…</p>
    <div v-else-if="result" class="retrieval-results">
      <header class="result-header">
        <h2><span role="status">找到 {{ result.results.length }} 个片段</span></h2>
        <button class="ask-button" type="button" :disabled="chatBusy" @click="emit('ask', result.query)"
          title="将本次检索词填入问答输入框，不会自动发送">
          {{ chatBusy ? '问答进行中' : '将检索词带到问答' }}
        </button>
      </header>
      <p v-if="query !== result.query" class="searched-term" :title="result.query">
        本次检索词「{{ result.query }}」
      </p>
      <p v-if="result.rerank_status?.startsWith('fallback_')" class="hint" role="status">
        重排暂不可用，已使用原检索顺序。
      </p>
      <p v-if="!result.results.length" class="empty">没有找到符合条件的资料。请调整检索词或筛选条件。</p>
      <ol v-else class="result-list">
        <li v-for="(hit, index) in result.results" :key="hit.chunk_id">
          <h3>
            <button class="result-title" type="button" @click="showSource(hit, index)">
              <span>{{ sourceLabel(scope, hit) }}</span>
              <span>查看原文 <span aria-hidden="true">↗</span></span>
            </button>
          </h3>
          <p class="metadata">
            第 {{ hit.start_line }}–{{ hit.end_line }} 行 · {{ hit.document_type?.toUpperCase() ?? '类型未知' }}
            · 版本 {{ hit.product_version ?? '未知' }}
            <template v-if="hit.title_path?.length"> · {{ hit.title_path.join(' / ') }}</template>
          </p>
          <p class="excerpt">{{ hit.text.slice(0, 240) }}{{ hit.text.length > 240 ? '…' : '' }}</p>
          <p v-if="admin && debug" class="hint">
            向量第 {{ hit.vector_rank ?? '—' }} 名（{{ hit.vector_score ?? '—' }}），
            关键词第 {{ hit.keyword_rank ?? '—' }} 名（{{ hit.keyword_score ?? '—' }}），
            {{ hit.score_kind }} 得分 {{ hit.score }}。
            融合后第 {{ hit.retrieval_rank ?? '—' }} 名，重排第 {{ hit.rerank_rank ?? '—' }} 名。
          </p>
        </li>
      </ol>
      <p v-if="admin && debug" class="hint">
        cosine 为向量相似度，bm25 为词项相关性，rrf 按名次融合。分数均不表示答案正确概率。
        请求 {{ result.request_id }}，耗时 {{ result.timings?.total_ms }} ms。
      </p>
      <details v-if="admin && debug && result.context" class="context-diagnostics">
        <summary>候选与入模上下文</summary>
        <p class="hint">重排状态 {{ result.rerank_status }}，输入估算 {{ result.context.input_tokens_estimate }} tokens，
          证据估算 {{ result.context.evidence_tokens_estimate }} tokens，计数方法 {{ result.context.token_count_method }}。
          去重 {{ result.context.dropped_duplicates }} 段，截断 {{ result.context.truncated_fragments }} 段。</p>
        <ol>
          <li v-for="candidate in result.candidates" :key="candidate.chunk_id">
            {{ sourceLabel(scope, candidate) }} · 召回第 {{ candidate.retrieval_rank }} 名 →
            重排第 {{ candidate.rerank_rank ?? '—' }} 名（{{ candidate.rerank_score ?? '—' }}）
          </li>
        </ol>
        <div v-for="citation in result.context_preview" :key="citation.id">
          <button class="text-button" type="button" @click="emit('source', citation)">
            {{ citation.id }} · {{ sourceLabel(scope, citation) }} · 第 {{ citation.start_line }}–{{ citation.end_line }} 行
          </button>
          <p>{{ citation.text.slice(0, 240) }}</p>
        </div>
      </details>
    </div>
    <p v-else class="empty">
      {{ scope.ids.length ? '检索后可在这里预览匹配片段，查看原文和行号。' : '请先选择知识库。' }}
    </p>
  </section>
</template>

<style scoped>
.retrieval-panel {
  min-width: 0;
  padding: 0;
  color: #1b322d;
  font-size: 15px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
h1 { font-size: 26px; font-weight: 600; line-height: 1.35; margin: 0; }
.intro, .hint, .metadata, .empty, .searched-term { color: #66756f; }
.intro { margin: 8px 0 24px; }
.search-form { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px; }
.search-input { position: relative; }
.search-input svg {
  position: absolute;
  top: 50%;
  left: 14px;
  transform: translateY(-50%);
  width: 19px;
  color: #66756f;
  pointer-events: none;
}
.search-input input { width: 100%; height: 46px; padding-left: 42px; font-size: 16px; border-color: #dfe7e3; }
.search-form .primary { padding: 0 22px; font-size: 15px; background: #146451; border-color: #146451; }
.search-form .primary:hover:not(:disabled) { background: #0e5343; }
.filter-bar { position: relative; padding: 10px 0 18px; border-bottom: 1px solid #dfe7e3; }
summary { cursor: pointer; color: #1b322d; font-weight: 600; padding: 8px 0; }
.filter-bar summary { padding-right: 80px; }
summary::marker { color: #146451; }
summary span { display: inline-block; color: #66756f; font-size: 13px; font-weight: 400; margin-left: 8px; }
.reset-filters {
  position: absolute;
  top: 12px;
  right: 0;
  padding: 8px 0 8px 6px;
  font-size: 14px;
  background: transparent;
  border: 0;
  color: #146451;
}
.filter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr));
  gap: 12px 16px;
  margin-top: 8px;
}
.filter-grid label { min-width: 0; }
label { font-size: 14px; color: #1b322d; }
.switches { display: flex; flex-wrap: wrap; gap: 8px 24px; margin: 16px 0 10px; }
.switches label { display: flex; align-items: center; gap: 8px; }
.switches input { width: 16px; height: 16px; margin: 0; accent-color: #146451; }
.hint, .metadata, .searched-term { margin: 4px 0 0; font-size: 13px; }
.empty { margin: 42px auto; text-align: center; }
.result-header, .result-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}
.result-header { margin-top: 22px; }
.result-header h2 { margin: 0; font-size: 16px; }
.ask-button { color: #146451; font-size: 14px; border-color: #dfe7e3; }
.searched-term { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.retrieval-results .result-list { list-style: none; margin: 0; padding: 0; }
.result-list li { padding: 20px 0; border-bottom: 1px solid #dfe7e3; }
.result-list h3 { margin: 0; }
.result-title {
  width: 100%;
  padding: 0;
  background: transparent;
  color: #1b322d;
  border: none;
  text-align: left;
  font-size: 17px;
  font-weight: 600;
}
.result-title span:first-child { overflow-wrap: anywhere; }
.result-title > span:last-child { color: #146451; font-size: 14px; font-weight: 500; white-space: nowrap; }
.result-title:hover:not(:disabled) { color: #146451; background: transparent; text-decoration: underline; }
.excerpt { margin: 10px 0 0; white-space: pre-wrap; line-height: 1.75; }
.context-diagnostics .text-button { font-size: 14px; color: #146451; text-align: left; }
</style>
