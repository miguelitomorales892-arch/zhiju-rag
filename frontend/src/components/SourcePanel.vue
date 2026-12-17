<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { Citation } from '../api/chat'
const props = defineProps<{ client: ApiClient; citation: Citation | null }>()
const emit = defineEmits<{ unavailable: [] }>()
const text = ref('')
const error = ref('')
const busy = ref(false)
const historical = ref(false)
const sourceUrl = ref('')
const fetchedAt = ref('')
const sourceHash = ref('')
let active: AbortController | undefined
const lines = computed(() => {
  const source = props.citation
  if (!source || !text.value) return []
  const start = Math.max(0, source.start_line - 5)
  return text.value
    .split(/\r\n|\r|\n/)
    .slice(start, Math.min(source.end_line + 4, start + 200))
    .map((content, index) => ({ number: start + index + 1, content }))
})
watch(
  () => props.citation,
  async (citation) => {
    active?.abort()
    text.value = ''
    error.value = ''
    busy.value = false
    historical.value = false
    sourceUrl.value = ''; fetchedAt.value = ''; sourceHash.value = ''
    if (!citation) return
    const controller = new AbortController()
    active = controller
    busy.value = true
    try {
      const response = await props.client.open(
        `/documents/${citation.document_id}/source?generation_id=${encodeURIComponent(citation.generation_id)}`,
        { signal: controller.signal },
      )
      const source = await response.text()
      if (!controller.signal.aborted) {
        text.value = source
        historical.value = response.headers.get('X-Source-State') === 'historical'
        const candidate = response.headers.get('X-Source-Url')
        if (candidate) {
          try { const parsed = new URL(candidate); if (parsed.protocol === 'https:' && !parsed.username && !parsed.password) sourceUrl.value = parsed.href } catch { /* 非法外链不渲染 */ }
        }
        fetchedAt.value = response.headers.get('X-Source-Fetched-At') ?? ''
        sourceHash.value = response.headers.get('X-Source-Hash') ?? ''
      }
    } catch (cause) {
      if (!controller.signal.aborted) {
        error.value = errorMessage(cause)
        emit('unavailable')
      }
    } finally {
      if (active === controller) busy.value = false
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => active?.abort())
</script>

<template>
  <aside class="panel source-panel" aria-label="原文来源">
    <span class="eyebrow">03 / 原文核对</span>
    <h2>答案背后的依据</h2>
    <div v-if="!citation" class="source-empty">
      <span aria-hidden="true">↖</span>
      <p>点击回答中的引用，<br />在这里查看对应原文。</p>
    </div>
    <template v-else
      ><h3 class="source-filename">{{ citation.filename }}</h3>
      <p class="muted">
        {{ citation.title_path.join(' / ') || '正文' }}<br />第 {{ citation.start_line }}–{{
          citation.end_line
        }}
        行 · 产品版本 {{ citation.product_version ?? '未知' }}
      </p>
      <p v-if="sourceUrl" class="fine-print"><a :href="sourceUrl" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">打开外部原网页</a><br />当前显示的是内部快照，外部页面可能已变化。<br />抓取时间：{{ fetchedAt }}<br />快照哈希：{{ sourceHash.slice(0, 16) }}…</p>
      <details class="request-detail">
        <summary>文档修订</summary>
        <code>{{ citation.upload_id }}</code>
      </details>
      <p v-if="busy" role="status">正在校验权限并读取原文…</p>
      <p v-if="historical" class="notice">历史版本：这是引用当时的原文，当前资料可能已更新。</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <div v-if="lines.length" class="source-lines" tabindex="0" aria-label="引用附近原文">
        <div
          v-for="line in lines"
          :key="line.number"
          :class="{
            highlighted: line.number >= citation.start_line && line.number <= citation.end_line,
          }"
        >
          <span class="line-number">{{ line.number }}</span
          ><code>{{ line.content || ' ' }}</code>
        </div>
      </div>
      <p v-if="/\.(pdf|docx|html?)$/i.test(citation.filename)" class="notice">当前为提取文本，行号对应提取结果；页码、段落或锚点见标题路径。PDF 表格按布局文本提取，复杂列序与合并单元格需对照原件核验。</p>
      <p class="fine-print">显示引用附近原文，最多200行；高亮范围来自实际文本位置。</p></template
    >
  </aside>
</template>
