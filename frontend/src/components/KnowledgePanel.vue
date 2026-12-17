<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch, watchEffect } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { SourceTarget } from '../api/chat'
import UploadPreview from './UploadPreview.vue'
import UrlImportPanel from './UrlImportPanel.vue'
import {
  stateLabel,
  type KnowledgeBase,
  type LibraryScope,
  type KnowledgeBaseStats,
  type Upload,
  type Generation,
  type DocumentRecord,
  type UploadResult,
} from '../api/knowledge'
const props = defineProps<{ client: ApiClient; admin: boolean; paused?: boolean; managing?: boolean }>()
const emit = defineEmits<{
  select: [scope: LibraryScope]
  changed: []
  manage: []
  preview: [target: SourceTarget]
}>()
const libraries = ref<KnowledgeBase[]>([])
const stats = ref<KnowledgeBaseStats | null>(null)
// 上传、预览和管理只操作当前库，附加库只加入检索和问答。
const selected = ref('')
const additional = ref<string[]>([])
const scopeIds = computed(() => selected.value ? [selected.value, ...additional.value] : [])
const names = computed(() => Object.fromEntries(libraries.value.map(item => [item.id, item.name])))
const otherLibraries = computed(() => libraries.value.filter(item => item.id !== selected.value))
watch([scopeIds, names], ([ids, directoryNames]) => emit('select', { ids, names: directoryNames }))
const section = ref<'documents' | 'uploads' | 'tasks'>('documents')
const uploadsLabel = computed(() => props.admin ? '上传与审批' : '上传记录')
const tool = ref<'create' | 'url' | null>(null)
// 初次进站默认选第一项，历史范围失效后必须等用户手动重选。
let requireSelection = false
const name = ref('')
const uploads = ref<Upload[]>([])
const documents = ref<DocumentRecord[]>([])
const byName = new Intl.Collator('zh-CN', { numeric: true })
const published = computed(() => documents.value
  .filter(doc => doc.current_generation_id)
  .sort((a, b) => byName.compare(a.name, b.name)))
const generations = ref<Generation[]>([])
const targets = ref<Record<string, string>>({})
const versions = ref<Record<string, string>>({})
const busy = ref(false)
const pendingRefresh = shallowRef<AbortController>()
const loading = computed(() => !!pendingRefresh.value)
const hidden = ref(document.hidden)
const paused = computed(() => props.paused || hidden.value)
const notice = ref('')
const error = ref('')
const offset = ref(0)
let selection = new AbortController()
const directory = shallowRef<AbortController>()
const latest = computed(() => {
  const map: Record<string, Generation> = {}
  for (const item of generations.value)
    if (!map[item.upload_id]) map[item.upload_id] = item
  return map
})
function fileType(filename: string): string {
  return filename.match(/\.(txt|md|markdown|pdf|docx|html?)$/i)?.[1].toUpperCase().replace('MARKDOWN', 'MD') ?? '文档'
}
function preview(doc: DocumentRecord): void {
  if (doc.current_generation_id)
    emit('preview', { document_id: doc.id, generation_id: doc.current_generation_id, filename: doc.name })
}
function cancelRefresh(): void {
  pendingRefresh.value?.abort()
  pendingRefresh.value = undefined
}
async function refresh(): Promise<void> {
  if (selection.signal.aborted || paused.value || !selected.value) return
  // 操作完成后主动刷新时，旧轮询结果不能覆盖刚提交的任务。
  cancelRefresh()
  const controller = new AbortController()
  pendingRefresh.value = controller
  const { signal } = controller
  const id = selected.value
  try {
    const [files, docs, tasks, totals] = await Promise.all([
      props.client.json<Upload[]>(
        `/knowledge-bases/${id}/uploads?offset=${offset.value}&limit=50`,
        { signal },
      ),
      props.client.json<DocumentRecord[]>(`/knowledge-bases/${id}/documents`, { signal }),
      props.admin
        ? props.client.json<Generation[]>(`/knowledge-bases/${id}/index-generations`, { signal })
        : Promise.resolve([]),
      // 汇总不可用时保留文档和审批入口，侧栏提示单独刷新。
      props.managing
        ? props.client.json<KnowledgeBaseStats>(`/knowledge-bases/${id}/stats`, { signal }).catch(() => null)
        : null,
    ])
    if (signal.aborted) return
    uploads.value = files
    documents.value = docs
    generations.value = tasks
    stats.value = totals
  } catch (cause) {
    if (!signal.aborted) error.value = errorMessage(cause)
    // Promise.all 中任一请求失败时，同时结束同批其余请求。
    controller.abort()
  } finally {
    if (pendingRefresh.value === controller) pendingRefresh.value = undefined
  }
}
function select(others: string[] = []): void {
  additional.value = others
  selection.abort()
  selection = new AbortController()
  cancelRefresh()
  uploads.value = []
  documents.value = []
  generations.value = []
  stats.value = null
  offset.value = 0
  section.value = 'documents'
  tool.value = null
  notice.value = ''
  error.value = ''
  void refresh()
}
function restoreLibraries(ids: string[]): boolean {
  requireSelection = !ids.every(id => Object.hasOwn(names.value, id))
  if (!requireSelection && ids.join() === scopeIds.value.join()) return true
  selected.value = requireSelection ? '' : ids[0]
  select(requireSelection ? [] : ids.slice(1))
  return !requireSelection
}
defineExpose({ restoreLibraries })
async function loadLibraries(createdId?: string): Promise<void> {
  if (selection.signal.aborted) return
  directory.value?.abort()
  const controller = new AbortController()
  directory.value = controller
  try {
    const all = await props.client.listAll<KnowledgeBase>('/knowledge-bases', controller.signal)
    if (controller.signal.aborted) return
    libraries.value = all.filter(item => item.status === 'active')
    if (!createdId && selected.value) {
      // 归档任一已选库后要求重新选择，避免静默缩小范围或改用第一个库。
      if (!scopeIds.value.every(id => Object.hasOwn(names.value, id))) {
        requireSelection = true
        selected.value = ''
        select()
        error.value = '所选知识库已不可用，请重新选择检索范围。'
        return
      }
      await refresh()
      return
    }
    const choice = createdId ? libraries.value.find(item => item.id === createdId)
      : requireSelection ? undefined : libraries.value[0]
    selected.value = choice?.id ?? ''
    select()
  } catch (cause) {
    if (!controller.signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (directory.value === controller) directory.value = undefined
  }
}
async function action(operation: () => Promise<unknown>): Promise<void> {
  if (busy.value) return
  const { signal } = selection
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await operation()
    if (!signal.aborted) await refresh()
  } catch (cause) {
    if (!signal.aborted) error.value = errorMessage(cause)
  } finally {
    busy.value = false
  }
}
async function createLibrary(): Promise<void> {
  await action(async () => {
    const library = await props.client.json<KnowledgeBase>('/knowledge-bases', {
      method: 'POST',
      body: JSON.stringify({ name: name.value.trim() }),
    })
    name.value = ''
    await loadLibraries(library.id)
  })
}
async function upload(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  if (!files.length || !selected.value) return
  await action(async () => {
    const { signal } = selection
    const form = new FormData()
    for (const file of files) form.append('files', file)
    const results = await props.client.json<UploadResult[]>(
      `/knowledge-bases/${selected.value}/uploads`,
      { method: 'POST', body: form },
    )
    if (signal.aborted) return
    section.value = 'uploads'
    offset.value = 0
    notice.value = results
      .map((item) => `${item.filename}：${item.error ?? '已提交，等待审批'}`)
      .join('\n')
  })
  input.value = ''
}
function showUrlPreview(): void {
  section.value = 'uploads'
  offset.value = 0
  void refresh()
}
function uploadState(item: Upload): string {
  const state = latest.value[item.id]?.status ?? item.index_status
  if (state === 'failed' && !props.admin) return '索引失败，请联系管理员'
  if (state) return stateLabel(state)
  if (item.auto_index_pending) return '已解析，等待自动入库'
  if (item.error_code?.startsWith('auto_index_')) return '自动入库未启动'
  return stateLabel(item.status)
}
function canIndex(item: Upload): boolean {
  if (item.status !== 'parsed' || item.auto_index_pending) return false
  const previous = latest.value[item.id]
  if (!previous) return !item.index_status || item.index_status === 'cancelled'
  return previous.status === 'cancelled' ||
    (['published', 'failed'].includes(previous.status) && previous.requires_lexical_rebuild)
}
async function review(item: Upload, decision: 'approve' | 'reject'): Promise<void> {
  const options = decision === 'approve'
    ? { document_id: targets.value[item.id] || null, product_version: versions.value[item.id]?.trim() || null }
    : {}
  await action(() =>
    props.client.json(`/uploads/${item.id}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision, ...options }),
    }),
  )
}
async function confirmUrl(item: Upload, decision: 'approve' | 'reject'): Promise<void> {
  await action(() => props.client.json(`/uploads/${item.id}/url-confirm`, { method: 'POST', body: JSON.stringify({ decision }) }))
}
async function refreshUrl(item: Upload): Promise<void> {
  await action(async () => {
    const response = await props.client.open(`/uploads/${item.id}/url-refresh`, { method: 'POST' }, 60000)
    const result = await response.json() as { unchanged: boolean }
    notice.value = result.unchanged ? '网页内容未变化，保留现有快照。' : '已生成新的网页预览，请确认后建立索引；旧版本仍可用。'
  })
}
async function reparse(item: Upload, mode: 'auto' | 'force'): Promise<void> {
  await action(() => props.client.json(`/uploads/${item.id}/reparse`, { method: 'POST', body: JSON.stringify({ mode }) }))
}
async function qualityReview(item: Upload, decision: 'approve' | 'reject'): Promise<void> {
  if (decision === 'approve' && !window.confirm('已对照原件核对全部 OCR 页、关键字段和表格，确认允许建立索引？')) return
  await action(() => props.client.json(`/uploads/${item.id}/quality-review`, { method: 'POST', body: JSON.stringify({ decision }) }))
}
function requestIndex(uploadId: string, documentId: string | null, productVersion: string | null): Promise<Generation> {
  return props.client.json<Generation>(`/uploads/${uploadId}/index`, {
    method: 'POST',
    body: JSON.stringify({ document_id: documentId, product_version: productVersion }),
  })
}
async function index(item: Upload): Promise<void> {
  const previous = latest.value[item.id]
  await action(() => requestIndex(
    item.id,
    targets.value[item.id] || previous?.document_id || null,
    versions.value[item.id]?.trim() || previous?.product_version || null,
  ))
}
async function rebuild(generationId: string): Promise<void> {
  await action(async () => {
    // 当前发布代次可能已不在最近 100 条任务中，不能用上传列表推测原件。
    const { signal } = selection
    const current = await props.client.json<Generation>(`/index-generations/${generationId}`, { signal })
    if (signal.aborted) return
    if (current.status !== 'published') throw new Error('文档版本已变更，请刷新后重试。')
    const result = await requestIndex(current.upload_id, current.document_id, current.product_version)
    notice.value = result.status === 'published'
      ? '当前索引已符合配置，无需重建。'
      : `索引状态：${stateLabel(result.status)}`
  })
}
async function retry(item: Upload): Promise<void> {
  const generation = latest.value[item.id]
  await action(() =>
    props.client.json(
      generation?.status === 'failed'
        ? `/index-generations/${generation.id}/retry`
        : `/uploads/${item.id}/retry`,
      { method: 'POST' },
    ),
  )
}
async function remove(item: DocumentRecord): Promise<void> {
  if (!window.confirm(`删除“${item.name}”将立即停用全部版本和历史来源，并由后台清理原件与索引。是否继续？`)) return
  await action(async () => {
    await props.client.open(`/documents/${item.id}`, { method: 'DELETE' })
    emit('changed')
    notice.value = '文档已隐藏，后台正在清理原件与索引。'
  })
}
async function cancelGeneration(item: Generation): Promise<void> {
  await action(() => props.client.json(`/index-generations/${item.id}/cancel`, { method: 'POST' }))
}
async function rollback(item: Generation): Promise<void> {
  const current = documents.value.find(doc => doc.id === item.document_id)?.current_generation_id
  if (!current) return
  await action(async () => {
    await props.client.json(`/index-generations/${item.id}/rollback`, {
      method: 'POST', body: JSON.stringify({ expected_current_generation_id: current }),
    })
    emit('changed')
    notice.value = '已回退到所选版本，后续检索使用该版本。'
  })
}
function generationName(item: Generation): string {
  return uploads.value.find(file => file.id === item.upload_id)?.original_name
    ?? documents.value.find(doc => doc.id === item.document_id)?.name ?? '文档'
}
function page(delta: number): void {
  offset.value = Math.max(0, offset.value + delta)
  void refresh()
}
function onVisibilityChange(): void {
  hidden.value = document.hidden
}
document.addEventListener('visibilitychange', onVisibilityChange)
watch(() => props.managing, managing => {
  if (managing) void refresh()
})
watch(paused, (inactive, _, onCleanup) => {
  if (inactive) return
  void loadLibraries()
  onCleanup(() => {
    directory.value?.abort()
    cancelRefresh()
  })
}, { immediate: true })
watchEffect(onCleanup => {
  if (paused.value || !selected.value || directory.value || busy.value || loading.value) return
  // 上一轮结束后再计时。等待人工审批的上传不需要快速轮询。
  const active = (props.managing && (stats.value?.processing_count ?? 0) > 0)
    || uploads.value.some(item => ['queued', 'processing'].includes(item.status)
      || (item.status === 'parsed' && item.auto_index_pending)
      || item.index_status === 'queued' || item.index_status === 'building')
    || generations.value.some(item => ['queued', 'building', 'deleting'].includes(item.status))
  const timer = setTimeout(() => void refresh(), active ? 3000 : 30000)
  onCleanup(() => clearTimeout(timer))
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  selection.abort()
  directory.value?.abort()
})
</script>

<template>
  <aside class="knowledge-panel" aria-label="知识库与文档">
    <div class="scope-heading">
      <label for="knowledge-scope">{{ managing ? '管理知识库' : '检索范围' }}</label>
      <button type="button" class="text-button" :disabled="loading || !!directory" @click="loadLibraries()">
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M20 10a8 8 0 1 0-1.4 7M20 4v6h-6" />
        </svg>刷新
      </button>
    </div>
    <select id="knowledge-scope" v-model="selected" @change="select()">
      <option v-if="!selected" value="">{{ libraries.length ? '请选择知识库' : '暂无可用知识库' }}</option>
      <option
        v-for="library in libraries"
        :key="library.id"
        :value="library.id"
      >
        {{ library.name }}
      </option>
    </select>
    <details v-if="!managing && selected && otherLibraries.length" class="extra-libraries">
      <summary>
        {{ additional.length ? '已选 ' + scopeIds.length + ' 个知识库' : '跨库检索与问答' }}
      </summary>
      <p class="fine-print">勾选一起查询的库。切换上方知识库后恢复单库检索。</p>
      <div class="library-options">
        <label v-for="item in otherLibraries" :key="item.id" class="check-option">
          <input v-model="additional" type="checkbox" :value="item.id"
            :disabled="scopeIds.length >= 100 && !additional.includes(item.id)" />
          {{ item.name }}
        </label>
      </div>
      <p v-if="scopeIds.length >= 100" class="fine-print">一次最多查询 100 个知识库。</p>
    </details>
    <p v-if="!managing && error" class="error" role="alert">{{ error }}</p>
    <slot />
    <div v-if="!managing" class="published">
      <div class="scope-heading">
        <h3>已发布文档 <span>{{ published.length }}</span></h3>
        <button type="button" class="text-button" @click="emit('manage')">管理文档</button>
      </div>
      <p v-if="additional.length" class="fine-print">仅展示「{{ names[selected] }}」的文档</p>
      <ul v-if="published.length" class="published-files">
        <li v-for="doc in published" :key="doc.id">
          <button type="button" :title="doc.name" @click="preview(doc)">
            <span class="file-type" aria-hidden="true">{{ fileType(doc.name) }}</span>
            <span class="file-name">{{ doc.name }}</span>
          </button>
        </li>
      </ul>
      <p v-else class="muted">{{ loading || directory ? '正在加载…' : selected ? '暂无已发布文档' : '请先选择知识库' }}</p>
    </div>
    <dl v-else-if="selected && stats" class="library-totals" aria-label="知识库统计">
      <dt>文档总数</dt><dd>{{ stats.document_count }}</dd>
      <dt>可检索文档</dt><dd>{{ stats.searchable_count }}</dd>
      <dt>{{ admin ? '处理中任务' : '我的处理中任务' }}</dt><dd>{{ stats.processing_count }}</dd>
      <dt>{{ admin ? '失败任务' : '我的失败任务' }}</dt><dd>{{ stats.failed_count }}</dd>
    </dl>
    <p v-else-if="selected" class="muted">{{ loading ? '正在统计…' : '统计暂不可用，请刷新。' }}</p>
  </aside>

  <section v-if="managing" class="document-workspace" aria-label="文档管理">
    <div class="document-heading">
      <h1>文档管理</h1>
      <div class="actions">
        <button v-if="admin && selected" :aria-expanded="tool === 'create'"
          @click="tool = tool === 'create' ? null : 'create'">新建知识库</button>
        <button v-if="admin && selected" :aria-expanded="tool === 'url'"
          @click="tool = tool === 'url' ? null : 'url'">导入网页</button>
        <label v-if="selected" class="upload-file" :class="{ disabled: busy }">
          <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5" />
          </svg>
          上传文件
          <input type="file" accept=".txt,.md,.markdown,.pdf,.docx,.html,.htm"
            multiple :disabled="busy" @change="upload" />
        </label>
      </div>
    </div>
    <p v-if="selected" class="fine-print">支持 TXT、Markdown、PDF、DOCX 和 HTML。每批最多 20 份，每份不超过 20 MiB。批准后自动入库，OCR 结果需复核。文档发布后即可提问。</p>
    <p v-else class="muted">{{ admin ? '请选择或新建知识库。' : '请选择知识库。没有可用的知识库时，请联系管理员。' }}</p>
    <form v-if="admin && (!selected || tool === 'create')" class="create-library" @submit.prevent="createLibrary">
      <input v-model="name" aria-label="新知识库名称" placeholder="新知识库名称" maxlength="100" required />
      <button class="primary" :disabled="busy || !name.trim()">新建</button>
    </form>
    <UrlImportPanel v-if="admin && selected && tool === 'url'" :client="client"
      :knowledge-base-id="selected" @changed="showUrlPreview" />
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>

    <div v-if="selected" class="document-sections" role="group" aria-label="文档管理视图">
      <button :aria-pressed="section === 'documents'" aria-controls="library-documents"
        @click="section = 'documents'">文档列表 <span>{{ documents.length }}</span></button>
      <button :aria-pressed="section === 'uploads'" aria-controls="upload-records"
        @click="section = 'uploads'">{{ uploadsLabel }}</button>
      <button v-if="admin" :aria-pressed="section === 'tasks'" aria-controls="generation-records"
        @click="section = 'tasks'">版本与任务</button>
    </div>
    <div v-if="selected && section === 'documents'" id="library-documents">
      <p v-if="!documents.length" class="muted">
        <template v-if="loading">正在加载文档…</template>
        <template v-else>暂无文档。上传文件后，可在「{{ uploadsLabel }}」中查看进度。</template>
      </p>
      <ul class="records">
        <li v-for="doc in documents" :key="doc.id" class="doc-row">
          <span class="file-type" aria-hidden="true">{{ fileType(doc.name) }}</span>
          <button v-if="doc.current_generation_id" class="preview-name" :title="doc.name" @click="preview(doc)">
            {{ doc.name }}
          </button>
          <span v-else class="unpublished">{{ doc.name }}</span>
          <small :class="{ ready: doc.current_generation_id }">{{ doc.current_generation_id ? '已发布' : '尚未就绪' }}</small>
          <div v-if="admin" class="actions">
            <button v-if="doc.current_generation_id" :disabled="busy" @click="rebuild(doc.current_generation_id)">按当前配置重建</button>
            <button class="text-button danger" :disabled="busy" @click="remove(doc)">删除</button>
          </div>
        </li>
      </ul>
      <p v-if="admin && documents.length" class="fine-print">重建保留原文档和版本。索引配置变化时，原文会重新发送到向量化服务，可能计费。</p>
    </div>
    <div v-if="selected && section === 'uploads'" id="upload-records">
      <p v-if="!uploads.length" class="muted">
        {{ loading ? '正在加载上传记录…' : '暂无上传记录。' }}
      </p>
      <ul class="records">
        <li v-for="item in uploads" :key="item.id" class="upload-row">
          <div class="record-heading">
            <strong>{{ item.source_title || item.original_name }}</strong>
            <span>{{ uploadState(item) }}</span>
          </div>
          <small v-if="item.error_code?.startsWith('auto_index_')" class="error">
            {{ admin ? '请检查审批权限、目标文档和索引配置，确认后可手动建立索引。' : '请联系管理员处理。' }}
          </small>
          <small v-else-if="item.error_code || latest[item.id]?.error_code" class="error">{{ latest[item.id]?.error_code ?? item.error_code }}</small>
          <small v-if="item.processing_version">处理版本 {{ item.processing_version }} · {{ item.parse_mode === 'force' ? '强制整页 OCR' : '自动检测' }}</small>
          <UploadPreview :client="client" :upload="item" />
          <div v-if="admin && item.status === 'url_preview'" class="actions">
            <button :disabled="busy" @click="confirmUrl(item, 'approve')">已核对，保存网页快照</button>
            <button :disabled="busy" @click="confirmUrl(item, 'reject')">取消网页预览</button>
          </div>
          <button v-if="admin && item.source_url && ['parsed', 'url_preview'].includes(item.status)" :disabled="busy" @click="refreshUrl(item)">重新抓取网页</button>
          <div v-if="admin && ['parsed', 'needs_review', 'failed'].includes(item.status) && item.original_name.toLowerCase().endsWith('.pdf')" class="actions">
            <button :disabled="busy" @click="reparse(item, 'auto')">新版本：自动检测</button>
            <button :disabled="busy" @click="reparse(item, 'force')">新版本：整页 OCR</button>
          </div>
          <div v-if="admin && item.status === 'needs_review'" class="actions">
            <button :disabled="busy" @click="qualityReview(item, 'approve')">已核对，允许索引</button>
            <button :disabled="busy" @click="qualityReview(item, 'reject')">取消此识别结果</button>
          </div>
          <div v-if="admin && (item.status === 'pending' || canIndex(item))" class="actions wrap">
            <input
              v-model="versions[item.id]"
              :aria-label="`${item.original_name}产品版本`"
              placeholder="产品版本（选填）"
              maxlength="100"
            />
            <select
              v-model="targets[item.id]"
              :aria-label="`${item.original_name}索引目标`"
            >
              <option :value="undefined">新建文档</option>
              <option v-for="doc in documents" :key="doc.id" :value="doc.id">
                更新：{{ doc.name }}
              </option>
            </select>
            <template v-if="item.status === 'pending'">
              <button class="primary" :disabled="busy" @click="review(item, 'approve')">批准并入库</button>
              <button :disabled="busy" @click="review(item, 'reject')">拒绝</button>
            </template>
            <button v-else :disabled="busy" @click="index(item)">
              {{ latest[item.id]?.status === 'cancelled' ? '重新建立索引' : latest[item.id] ? '重建关键词索引' : '建立索引' }}</button
            ><small>入库会将文档内容发送至向量化服务，可能计费。</small>
          </div>
          <button
            v-if="
              item.status === 'failed' ||
              (admin &&
                latest[item.id]?.status === 'failed' &&
                !latest[item.id]?.requires_lexical_rebuild)
            "
            :disabled="busy"
            @click="retry(item)"
          >
            重试
          </button>
        </li>
      </ul>
      <div v-if="offset || uploads.length === 50" class="actions">
        <button :disabled="!offset || loading" @click="page(-50)">上一页</button
        ><button :disabled="uploads.length < 50 || loading" @click="page(50)">
          下一页
        </button>
      </div>
    </div>
    <div v-if="admin && selected && section === 'tasks'" id="generation-records">
      <p v-if="!generations.length" class="muted">暂无后台任务。</p>
      <p v-else class="fine-print">旧版本保留至文档删除。取消索引保留原件，清理失败后后台会重试。</p>
      <ul class="records">
        <li v-for="item in generations" :key="item.id" class="record-heading">
          <strong>{{ generationName(item) }}</strong>
          <span>{{ stateLabel(item.status) }} · {{ item.product_version ?? '未知版本' }}</span>
          <small v-if="item.error_code" class="error">{{ item.error_code }}</small>
          <button v-if="item.status === 'retired' && documents.some(doc => doc.id === item.document_id && doc.current_generation_id)"
            :disabled="busy" @click="rollback(item)">回退到此版本</button>
          <button v-if="['queued', 'building', 'failed'].includes(item.status)"
            :disabled="busy" @click="cancelGeneration(item)">取消索引</button>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.knowledge-panel,
.published {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
}
.scope-heading,
.document-heading,
.record-heading,
.doc-row,
.actions,
.create-library {
  display: flex;
  align-items: center;
  gap: 10px;
}
.scope-heading,
.document-heading { justify-content: space-between; }
.scope-heading label,
.scope-heading h3 { margin: 0; font-size: 14px; font-weight: 600; color: #1b322d; }
.scope-heading h3 span { margin-left: 4px; color: #66756f; font-size: 13px; font-weight: 400; }
.scope-heading .text-button { display: inline-flex; align-items: center; gap: 4px; padding: 6px 2px; color: #146451; font-size: 13px; }
#knowledge-scope { width: 100%; min-width: 0; margin-top: 8px; text-overflow: ellipsis; }
.extra-libraries { grid-column: 1 / -1; margin-top: 10px; font-size: 14px; overflow-wrap: anywhere; }
.extra-libraries summary { color: #146451; cursor: pointer; font-weight: 500; }
.library-options { max-height: min(30vh, 220px); overflow-y: auto; }
.library-options label { cursor: pointer; }
.library-options input { flex: none; }
.published,
.library-totals { margin-top: 24px; padding-top: 14px; border-top: 1px solid #dfe7e3; }
.library-totals { display: grid; grid-template-columns: 1fr auto; gap: 14px; font-size: 14px; color: #66756f; }
.library-totals dd { margin: 0; color: #1b322d; font-variant-numeric: tabular-nums; }
.published-files,
.records { list-style: none; padding: 0; margin: 0; }
.published-files { margin: 8px -6px 0; padding: 2px; min-height: 0; max-height: calc(100dvh - 230px); overflow-y: auto; }
.published-files button {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 4px;
  border: 0;
  background: transparent;
  color: #1b322d;
  font-size: 14px;
  text-align: left;
  outline-offset: -2px;
}
.published-files button:hover { background: #e6efea; color: #146451; }
.file-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.file-type {
  flex: 0 0 34px;
  border: 1px solid #d6e3dd;
  border-radius: 5px;
  color: #396557;
  background: #fff;
  font-size: 10px;
  font-weight: 600;
  line-height: 20px;
  text-align: center;
}
.document-workspace { min-width: 0; overflow-wrap: anywhere; }
.document-heading,
.actions,
.record-heading,
.doc-row { flex-wrap: wrap; }
.document-heading { gap: 16px; }
.actions { gap: 8px; }
.upload-file {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 14px;
  border-radius: 8px;
  color: #fff;
  background: #146451;
  font-size: 14px;
  line-height: 1.4;
}
.upload-file:hover { background: #0e5040; }
.upload-file:focus-within { outline: 3px solid #8bbca0; outline-offset: 3px; }
.upload-file.disabled { opacity: .5; }
.upload-file input { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; cursor: pointer; }
.create-library { max-width: 440px; margin: 18px 0; }
.create-library input { flex: 1; min-width: 0; }
.document-workspace .fine-print,
.record-heading span,
.records small { color: #66756f; font-size: 13px; line-height: 1.7; }
.document-workspace .fine-print { margin: 12px 0; }
.document-sections {
  display: flex;
  gap: clamp(14px, 3vw, 32px);
  margin-top: 16px;
  border-bottom: 1px solid #dfe7e3;
  overflow-x: auto;
}
.document-sections button {
  padding: 12px 0;
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 0;
  background: transparent;
  color: #66756f;
  font-size: 14px;
  white-space: nowrap;
  outline-offset: -3px;
}
.document-sections button[aria-pressed="true"] { color: #146451; font-weight: 600; border-bottom-color: currentColor; }
.document-sections span { margin-left: 4px; font-variant-numeric: tabular-nums; }
.records > li { padding: 16px 0; border-bottom: 1px solid #dfe7e3; font-size: 14px; }
.records strong { flex: 1 1 50%; font-weight: 550; }
.records small.error { color: #a13c2e; }
.records .ready { color: #146451; }
.preview-name,
.unpublished { flex: 1 1 140px; min-width: 0; }
.preview-name { border: 0; padding: 4px 0; background: transparent; text-align: left; font-size: 15px; color: #146451; overflow-wrap: anywhere; }
.preview-name:hover { text-decoration: underline; }
.upload-row { display: grid; grid-template-columns: minmax(0, 1fr); gap: 9px; }
.upload-row > button { justify-self: start; }
.upload-row :deep(button + button) { margin-left: 6px; }
.upload-row :deep(pre) { font-size: 13px; line-height: 1.65; }
.upload-row .actions :is(input, select) { flex: 1 1 180px; min-width: 0; max-width: 100%; }

@media (max-width: 760px) {
  .published, .library-totals { display: none; }
  .knowledge-panel { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 0 10px; }
  .scope-heading { display: contents; }
  .scope-heading label { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .scope-heading .text-button { grid-area: 1 / 2; min-height: 40px; }
  #knowledge-scope { grid-area: 1 / 1; margin-top: 0; }
  .knowledge-panel .error { grid-column: 1 / -1; }
  .doc-row .actions { width: 100%; }
  .document-heading .actions { gap: 6px; }
  .document-heading button, .upload-file { padding: 9px 10px; font-size: 13px; }
}
</style>
