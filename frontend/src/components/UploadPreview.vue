<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import type { Upload } from '../api/knowledge'
const props = defineProps<{ client: ApiClient; upload: Upload }>()
const text = ref('')
const error = ref('')
let active: AbortController | undefined
function clear(): void { active?.abort(); text.value = ''; error.value = '' }
watch(() => props.upload.status, clear)
onBeforeUnmount(clear)
async function load(original: boolean): Promise<void> {
  clear()
  const controller = new AbortController()
  active = controller
  try {
    const response = await props.client.open(`/uploads/${props.upload.id}/${original ? 'original' : 'preview'}`, { signal: controller.signal })
    if (original) {
      const blob = await response.blob()
      if (controller.signal.aborted) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url; link.download = props.upload.original_name; link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } else {
      const result = await response.text()
      if (!controller.signal.aborted) text.value = result
    }
  } catch (cause) { if (!controller.signal.aborted) error.value = errorMessage(cause) }
}
</script>
<template>
  <div>
    <p v-if="upload.source_url" class="fine-print">来源：{{ upload.source_url }}<br />抓取时间：{{ upload.fetched_at }}<br />内容哈希：{{ upload.content_hash?.slice(0, 16) }}…</p>
    <button type="button" @click="load(true)">下载原件核对</button>
    <button v-if="['parsed', 'needs_review', 'url_preview'].includes(upload.status)" type="button" @click="load(false)">预览提取文本</button>
    <p v-if="upload.status === 'needs_review'" class="notice">OCR 结果尚未进入索引。请下载原件，逐页核对识别内容、数字、代码和表格，再由管理员确认。</p>
    <ul v-if="upload.parse_report?.pages?.length" class="ocr-pages">
      <li v-for="page in upload.parse_report.pages" :key="page.page">第 {{ page.page }} 页：OCR 提取<span v-if="page.min_score != null">，最低行置信分数 {{ page.min_score.toFixed(2) }}（不代表正确率）</span>。{{ page.warnings.join('；') }}</li>
    </ul>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="text">
      <p class="notice">请先核对标题、代码和表格，再建立索引。PDF 页码、DOCX 段落和 HTML 锚点保留在定位标题中。复杂 PDF 的列序、跨页表格及 DOCX 合并单元格需对照原件，扫描页的 OCR 可能丢失布局、缩进或字符，需逐项核对。</p>
      <button type="button" @click="clear">关闭预览</button>
      <pre style="max-height: 24rem; overflow: auto; white-space: pre-wrap">{{ text }}</pre>
    </template>
  </div>
</template>

<style scoped>
.ocr-pages { padding-left: 1.2rem; }
.ocr-pages li { display: list-item; padding: 0.3rem 0; border: 0; }
</style>
