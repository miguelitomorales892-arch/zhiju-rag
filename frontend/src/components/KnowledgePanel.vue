<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import UploadPreview from './UploadPreview.vue'
import UrlImportPanel from './UrlImportPanel.vue'
import {
  stateLabel,
  type KnowledgeBase,
  type Upload,
  type Generation,
  type DocumentRecord,
  type UploadResult,
} from '../api/knowledge'
const props = defineProps<{ client: ApiClient; admin: boolean; paused?: boolean }>()
const emit = defineEmits<{ select: [id: string, name: string]; changed: [] }>()
const libraries = ref<KnowledgeBase[]>([])
const selected = ref('')
// 会话恢复可能早于知识库目录返回；此时不能随后自动改选第一项。
let restoredSelection = false
const name = ref('')
const uploads = ref<Upload[]>([])
const documents = ref<DocumentRecord[]>([])
const generations = ref<Generation[]>([])
const targets = ref<Record<string, string>>({})
const versions = ref<Record<string, string>>({})
const busy = ref(false)
const loading = ref(false)
const notice = ref('')
const error = ref('')
const offset = ref(0)
let selection = new AbortController()
let directory: AbortController | undefined
const latest = computed(() => {
  const map: Record<string, Generation> = {}
  for (const item of generations.value)
    if (!map[item.upload_id]) map[item.upload_id] = item
  return map
})
async function refresh(): Promise<void> {
  const { signal } = selection
  if (signal.aborted || props.paused || !selected.value || loading.value) return
  const id = selected.value
  loading.value = true
  try {
    const [files, docs, tasks] = await Promise.all([
      props.client.json<Upload[]>(
        `/knowledge-bases/${id}/uploads?offset=${offset.value}&limit=50`,
        { signal },
      ),
      props.client.json<DocumentRecord[]>(`/knowledge-bases/${id}/documents`, { signal }),
      props.admin
        ? props.client.json<Generation[]>(`/knowledge-bases/${id}/index-generations`, { signal })
        : Promise.resolve([]),
    ])
    if (signal.aborted) return
    uploads.value = files
    documents.value = docs
    generations.value = tasks
  } catch (cause) {
    if (!signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
function select(): void {
  selection.abort()
  selection = new AbortController()
  loading.value = false
  uploads.value = []
  documents.value = []
  generations.value = []
  offset.value = 0
  emit(
    'select',
    selected.value,
    libraries.value.find((item) => item.id === selected.value)?.name ?? '',
  )
  void refresh()
}
function restoreLibrary(id: string): boolean {
  restoredSelection = true
  const exists = libraries.value.some(library => library.id === id)
  selected.value = exists ? id : ''
  select()
  return exists
}
defineExpose({ restoreLibrary })
async function loadLibraries(createdId?: string): Promise<void> {
  if (selection.signal.aborted) return
  directory?.abort()
  const controller = new AbortController()
  directory = controller
  try {
    const all = await props.client.listAll<KnowledgeBase>('/knowledge-bases', controller.signal)
    if (controller.signal.aborted) return
    libraries.value = all.filter(item => item.status === 'active')
    const id = createdId ?? selected.value
    const current = libraries.value.find(item => item.id === id)
    if (!createdId && current) {
      emit('select', current.id, current.name)
      await refresh()
      return
    }
    // 管理页可能归档了当前库，不能自动把原问题发往另一个库。
    const choice = !id && !restoredSelection ? libraries.value[0] : current
    selected.value = choice?.id ?? ''
    select()
  } catch (cause) {
    if (!controller.signal.aborted) error.value = errorMessage(cause)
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
    await refresh()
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
    const form = new FormData()
    for (const file of files) form.append('files', file)
    const results = await props.client.json<UploadResult[]>(
      `/knowledge-bases/${selected.value}/uploads`,
      { method: 'POST', body: form },
    )
    notice.value = results
      .map((item) => `${item.filename}：${item.error ?? '已提交，等待审批'}`)
      .join('\n')
  })
  input.value = ''
}
async function review(item: Upload, decision: string): Promise<void> {
  await action(() =>
    props.client.json(`/uploads/${item.id}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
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
watch(() => props.paused, (paused, _, onCleanup) => {
  if (paused) return
  void loadLibraries()
  const timer = setInterval(() => {
    if (!busy.value) void refresh()
  }, 3000)
  onCleanup(() => clearInterval(timer))
}, { immediate: true })
onBeforeUnmount(() => {
  selection.abort()
  directory?.abort()
})
</script>

<template>
  <aside class="panel knowledge-panel" aria-label="知识库与文档">
    <div class="panel-heading">
      <span class="eyebrow">01 / 知识来源</span
      ><button class="text-button" :disabled="loading" @click="loadLibraries()">
        刷新
      </button>
    </div>
    <h2>我的知识库</h2>
    <label for="knowledge-scope">检索范围</label>
    <select id="knowledge-scope" v-model="selected" @change="select">
      <option v-if="!selected" value="">{{ libraries.length ? '请选择知识库' : '暂无可用知识库' }}</option>
      <option
        v-for="library in libraries"
        :key="library.id"
        :value="library.id"
      >
        {{ library.name }}
      </option>
    </select>
    <form v-if="admin" class="inline-form" @submit.prevent="createLibrary">
      <input
        v-model="name"
        aria-label="新知识库名称"
        placeholder="新知识库名称"
        maxlength="100"
        required
      /><button :disabled="busy || !name.trim()">新建</button>
    </form>
    <UrlImportPanel v-if="admin && selected" :client="client" :knowledge-base-id="selected" @changed="refresh" />
    <div v-if="selected" class="upload-box">
      <label class="file-label"
        >上传 TXT / Markdown / PDF / DOCX / HTML<input
          type="file"
          accept=".txt,.md,.markdown,.pdf,.docx,.html,.htm"
          multiple
          :disabled="busy"
          @change="upload"
      /></label>
      <p class="fine-print">
        每批最多20份，每份20 MiB。审批、解析和索引完成后可用于问答。
      </p>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="notice" role="status">{{ notice }}</p>
    <h3>文档与处理状态</h3>
    <p v-if="!uploads.length" class="muted">
      {{ selected ? '还没有上传申请。' : '请选择或创建知识库。' }}
    </p>
    <ul class="document-list">
      <li v-for="item in uploads" :key="item.id">
        <strong>{{ item.source_title || item.original_name }}</strong
        ><span class="state">{{
          stateLabel(latest[item.id]?.status ?? item.status)
        }}</span
        ><small
          v-if="item.error_code || latest[item.id]?.error_code"
          class="error"
          >{{ latest[item.id]?.error_code ?? item.error_code }}</small
        >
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
        <div v-if="admin && item.status === 'pending'" class="actions">
          <button :disabled="busy" @click="review(item, 'approve')">
            批准解析</button
          ><button :disabled="busy" @click="review(item, 'reject')">
            拒绝
          </button>
        </div>
        <div
          v-if="
            admin &&
            item.status === 'parsed' &&
            (!latest[item.id] ||
              latest[item.id]?.status === 'cancelled' ||
              (['published', 'failed'].includes(latest[item.id]?.status ?? '') &&
                latest[item.id]?.requires_lexical_rebuild))
          "
          class="actions wrap"
        >
          <input
            v-model="versions[item.id]"
            :aria-label="`${item.original_name}产品版本`"
            placeholder="产品版本（留空为未知）"
            maxlength="100"
          />
          <select
            v-model="targets[item.id]"
            :aria-label="`${item.original_name}索引目标`"
          >
            <option :value="undefined">新建文档</option>
            <option v-for="doc in documents" :key="doc.id" :value="doc.id">
              更新：{{ doc.name }}
            </option></select
          ><button :disabled="busy" @click="index(item)">
            {{ latest[item.id]?.status === 'cancelled' ? '重新建立索引' : latest[item.id] ? '重建关键词索引' : '建立索引' }}</button
          ><small>原文将发送到已配置的向量化服务。</small>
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
    <details v-if="admin && generations.length" class="request-detail">
      <summary>版本与后台任务</summary>
      <p class="fine-print">旧版本保留至文档删除。取消索引保留原件；清理失败后后台会重试。</p>
      <ul class="document-list">
        <li v-for="item in generations" :key="item.id">
          <strong>{{ generationName(item) }}</strong>
          <span class="state">{{ stateLabel(item.status) }} · {{ item.product_version ?? '未知版本' }}</span>
          <small v-if="item.error_code" class="error">{{ item.error_code }}</small>
          <div class="actions wrap">
            <button v-if="item.status === 'retired' && documents.some(doc => doc.id === item.document_id && doc.current_generation_id)"
              :disabled="busy" @click="rollback(item)">回退到此版本</button>
            <button v-if="['queued', 'building', 'failed'].includes(item.status)"
              :disabled="busy" @click="cancelGeneration(item)">取消索引</button>
          </div>
        </li>
      </ul>
    </details>
    <template v-if="documents.length"
      ><h3>已建立的文档</h3>
      <p v-if="admin" class="fine-print">重建保留原文档和版本。索引配置变化时，原文会重新发送到向量化服务，可能计费。</p>
      <ul class="document-list compact">
        <li v-for="doc in documents" :key="doc.id">
          <span>{{ doc.name }}</span
          ><small>{{ doc.current_generation_id ? '已发布' : '尚未就绪' }}</small>
          <button v-if="admin && doc.current_generation_id" :disabled="busy" @click="rebuild(doc.current_generation_id)">
            按当前配置重建
          </button>
          <button
            v-if="admin"
            class="text-button danger"
            :disabled="busy"
            @click="remove(doc)"
          >
            删除
          </button>
        </li>
      </ul></template
    >
  </aside>
</template>
