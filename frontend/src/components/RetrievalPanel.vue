<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { Citation } from '../api/chat'
import type { SearchOptions, SearchResponse, SearchHit } from '../api/retrieval'

const props = defineProps<{
  client: ApiClient
  knowledgeBase: string
  admin: boolean
  invalidation: number
}>()
const emit = defineEmits<{
  options: [value: SearchOptions]
  source: [value: Citation]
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
const busy = ref(false)
const result = ref<SearchResponse | null>(null)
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
defineExpose({ restoreOptions })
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
watch(() => props.knowledgeBase, reset)
watch(() => props.invalidation, reset)
watch(debug, reset)
async function search(): Promise<void> {
  if (!props.knowledgeBase || !query.value.trim() || busy.value) return
  reset()
  emit('clear')
  const controller = new AbortController()
  active = controller
  busy.value = true
  try {
    const response = await props.client.json<SearchResponse>(
      props.admin && debug.value ? '/retrieval/debug' : '/retrieval/search',
      {
        method: 'POST',
        signal: controller.signal,
        body: JSON.stringify({
          query: query.value,
          knowledge_base_ids: [props.knowledgeBase],
          options: options.value,
        }),
      },
    )
    if (active === controller && !controller.signal.aborted)
      result.value = response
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
  <section class="panel retrieval-panel" aria-label="资料检索与筛选">
    <details>
      <summary>检索资料与筛选</summary>
      <p class="fine-print">
        筛选同时用于依据问答。比较和摘要使用单独勾选的代次。只检索资料不会调用回答模型。
      </p>
      <div class="filter-grid">
        <label>重排优化<select v-model="rerank" aria-label="重排优化">
          <option value="">服务默认</option>
          <option value="true">启用</option><option value="false">关闭</option>
        </select></label>
        <label>补充相邻上下文<select v-model="expandContext" aria-label="补充相邻上下文">
          <option value="">服务默认</option>
          <option value="true">启用</option><option value="false">关闭</option>
        </select></label>
        <label
          >检索方式<select v-model="mode" aria-label="检索方式">
            <option value="">服务默认</option>
            <option value="vector">语义检索</option>
            <option value="keyword">关键词检索</option>
            <option value="hybrid">混合检索</option>
          </select></label
        >
        <label
          >项目标签<input
            v-model="project"
            aria-label="项目标签筛选"
            maxlength="100"
            placeholder="不限制"
        /></label>
        <label
          >产品版本<input
            v-model="version"
            aria-label="产品版本筛选"
            :disabled="unknown"
            maxlength="100"
            placeholder="不限制"
        /></label>
        <label
          >文档类型<select v-model="type" aria-label="文档类型筛选">
            <option value="">全部类型</option>
            <option v-if="savedTypes.length > 1" value="saved">{{ savedTypes.join("、") }}（会话范围）</option>
            <option value="txt">TXT</option>
            <option value="markdown">Markdown</option>
            <option value="pdf">PDF</option>
            <option value="docx">DOCX</option>
            <option value="html">HTML</option>
          </select></label
        >
      </div>
      <label class="check-option"
        ><input
          v-model="unknown"
          type="checkbox"
          aria-label="仅未知版本"
        />仅未知版本</label
      >
      <p class="fine-print">
        仅查询已发布且仍有效的资料；归档、待审和删除内容不可检索。
      </p>
      <form class="inline-form" @submit.prevent="search">
        <input
          v-model="query"
          aria-label="检索问题"
          maxlength="4096"
          placeholder="输入术语或问题，先查看资料"
          required
        />
        <button :disabled="busy || !knowledgeBase || !query.trim()">
          {{ busy ? '检索中…' : '检索资料' }}
        </button>
      </form>
      <label v-if="admin" class="check-option"
        ><input
          v-model="debug"
          aria-label="显示检索诊断"
          type="checkbox"
        />显示检索诊断</label
      >
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <div v-if="result" class="retrieval-results">
        <p v-if="result.rerank_status?.startsWith('fallback_')" role="status">
          重排暂不可用，已使用原检索顺序。
        </p>
        <p v-if="!result.results.length" role="status">
          没有找到符合条件的资料。
        </p>
        <ol v-else>
          <li v-for="(hit, index) in result.results" :key="hit.chunk_id">
            <button class="text-button" @click="showSource(hit, index)">
              {{ hit.filename }} · 第{{ hit.start_line }}–{{ hit.end_line }}行
            </button>
            <small
              >版本 {{ hit.product_version ?? '未知' }} ·
              {{ hit.document_type ?? '类型未知' }}</small
            >
            <p>{{ hit.text.slice(0, 240) }}</p>
            <p v-if="admin && debug" class="fine-print">
              向量：第{{ hit.vector_rank ?? '—' }}名 /
              {{ hit.vector_score ?? '—' }}；关键词：第{{
                hit.keyword_rank ?? '—'
              }}名 / {{ hit.keyword_score ?? '—' }}；{{ hit.score_kind }}：{{
                hit.score
              }}
              ；融合后第{{ hit.retrieval_rank ?? '—' }}名，重排第{{ hit.rerank_rank ?? '—' }}名。
            </p>
          </li>
        </ol>
        <p v-if="admin && debug" class="fine-print">
          cosine 为向量相似度，bm25 为词项相关性，rrf
          按名次融合；均不表示答案正确概率。请求 {{ result.request_id }}，耗时
          {{ result.timings?.total_ms }}ms。
        </p>
        <details v-if="admin && debug && result.context" class="context-diagnostics">
          <summary>候选与入模上下文</summary>
          <p class="fine-print">重排状态 {{ result.rerank_status }}；输入估算 {{ result.context.input_tokens_estimate }} tokens，
            证据估算 {{ result.context.evidence_tokens_estimate }} tokens；计数方法 {{ result.context.token_count_method }}。
            去重 {{ result.context.dropped_duplicates }} 段，截断 {{ result.context.truncated_fragments }} 段。</p>
          <ol>
            <li v-for="candidate in result.candidates" :key="candidate.chunk_id">
              {{ candidate.filename }}：召回第{{ candidate.retrieval_rank }}名 →
              重排第{{ candidate.rerank_rank ?? '—' }}名（{{ candidate.rerank_score ?? '—' }}）
            </li>
          </ol>
          <div v-for="citation in result.context_preview" :key="citation.id">
            <button class="text-button" @click="emit('source', citation)">
              {{ citation.id }} · {{ citation.filename }} · 第{{ citation.start_line }}–{{ citation.end_line }}行
            </button>
            <p>{{ citation.text.slice(0, 240) }}</p>
          </div>
        </details>
      </div>
    </details>
  </section>
</template>
