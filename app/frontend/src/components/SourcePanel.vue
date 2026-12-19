<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ApiClient, ApiError, errorMessage } from '../api/client'
import type { SourceTarget } from '../api/chat'

const props = defineProps<{ client: ApiClient; citation: SourceTarget | null; label?: string | null }>()
const emit = defineEmits<{ unavailable: []; close: [] }>()
const reference = computed(() => props.citation && 'start_line' in props.citation ? props.citation : null)
const pageSize = 200
const sourceLines = shallowRef<string[]>([])
const visibleCount = ref(pageSize)
const error = ref('')
const retry = ref(0)
const busy = ref(false)
const historical = ref(false)
const sourceUrl = ref('')
const fetchedAt = ref('')
const sourceHash = ref('')
const panel = ref<HTMLElement | null>(null)
const returnPoint = shallowRef<{ button: HTMLButtonElement | null; top: number; narrow: boolean } | null>(null)
let active: AbortController | undefined
const lines = computed(() => {
  // 引用保留前后各四行。文档预览从第一行起，分批渲染同一次授权读取的正文。
  const cite = reference.value
  const start = cite ? Math.max(0, cite.start_line - 5) : 0
  const end = cite ? Math.min(cite.end_line + 4, start + pageSize) : visibleCount.value
  return sourceLines.value.slice(start, end).map((content, index) => ({
    number: start + index + 1,
    content,
  }))
})
// 窄屏下原文在主区域之后。仅选中新的来源时定位，重试不覆盖返回位置。
watch(() => props.citation, async (citation) => {
  returnPoint.value = null
  if (!citation) return
  const focused = document.activeElement
  returnPoint.value = {
    button: focused instanceof HTMLButtonElement ? focused : null,
    top: window.scrollY,
    narrow: window.matchMedia?.('(max-width: 1150px)').matches ?? false,
  }
  // 同一轮渲染还会执行 v-show，等待面板可见后再转移焦点。
  await nextTick()
  if (citation !== props.citation) return
  panel.value?.focus({ preventScroll: true })
  if (returnPoint.value.narrow) panel.value?.scrollIntoView({ block: 'start' })
})

async function closePanel(): Promise<void> {
  const point = returnPoint.value
  active?.abort()
  emit('close')
  if (!point) return
  await nextTick()
  if (point.button?.isConnected) {
    point.button.focus({ preventScroll: true })
    if (point.narrow) point.button.scrollIntoView({ block: 'center' })
  } else if (point.narrow) {
    // 部分触屏浏览器点击按钮时不移动焦点。
    window.scrollTo({ top: point.top })
  }
}

watch(
  [() => props.citation, retry],
  async ([citation]) => {
    active?.abort()
    sourceLines.value = []
    visibleCount.value = pageSize
    error.value = ''
    busy.value = false
    historical.value = false
    sourceUrl.value = ''
    fetchedAt.value = ''
    sourceHash.value = ''
    if (!citation) return
    const controller = new AbortController()
    active = controller
    busy.value = true
    try {
      const response = await props.client.open(
        `/documents/${encodeURIComponent(citation.document_id)}/source?generation_id=${encodeURIComponent(citation.generation_id)}`,
        { signal: controller.signal },
      )
      const source = await response.text()
      if (controller.signal.aborted) return
      sourceLines.value = source ? source.split(/\r\n|\r|\n/) : []
      historical.value = response.headers.get('X-Source-State') === 'historical'
      fetchedAt.value = response.headers.get('X-Source-Fetched-At') ?? ''
      sourceHash.value = response.headers.get('X-Source-Hash') ?? ''
      const candidate = response.headers.get('X-Source-Url')
      if (candidate) {
        try {
          const parsed = new URL(candidate)
          if (parsed.protocol === 'https:' && !parsed.username && !parsed.password) sourceUrl.value = parsed.href
        } catch {
          // 无效外链不影响已授权的内部快照。
        }
      }
    } catch (cause) {
      if (controller.signal.aborted) return
      // 暂时读不到原文时仅重试本次读取，撤权、删除等情况仍清空关联回答。
      const temporary = cause instanceof ApiError
        ? cause.status >= 500 || cause.status === 408 || cause.status === 429
        : cause instanceof TypeError || (cause instanceof DOMException && cause.name === 'TimeoutError')
      if (temporary) error.value = errorMessage(cause)
      else emit('unavailable')
    } finally {
      if (active === controller) busy.value = false
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => active?.abort())
</script>

<template>
  <aside
    v-show="citation"
    ref="panel"
    class="panel source-panel"
    aria-labelledby="source-heading"
    tabindex="-1"
    @keydown.esc.stop.prevent="closePanel"
  >
    <template v-if="citation">
      <header class="source-heading">
        <h2 id="source-heading">{{ reference ? '引用原文' : '文档预览' }}</h2>
        <button v-if="returnPoint?.narrow" type="button" class="source-return" @click="closePanel">
          {{ reference ? '返回引用处' : '返回文档列表' }}
        </button>
        <button type="button" class="source-close" aria-label="关闭原文" title="关闭原文 (Esc)" @click="closePanel">
          <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
            <path d="M4 4l12 12M16 4L4 16" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
          </svg>
        </button>
      </header>

      <h3 class="source-filename">{{ label ?? citation.filename }}</h3>
      <p v-if="reference" class="source-location">
        <span v-if="reference.title_path.length">{{ reference.title_path.join(' / ') }}</span>
        第 {{ reference.start_line }}–{{ reference.end_line }} 行
        <template v-if="reference.product_version"> · 版本 {{ reference.product_version }}</template>
      </p>
      <p v-if="busy" role="status">正在校验权限并读取原文…</p>
      <p v-else-if="error" role="alert" class="error">
        {{ error }} <button type="button" @click="retry++">重试读取原文</button>
      </p>
      <template v-else>
        <p v-if="historical" class="historical">历史版本 · 当前资料可能已更新</p>
        <div v-if="lines.length" class="source-lines" tabindex="0" :aria-label="reference ? '引用附近原文' : '文档原文'">
          <div
            v-for="line in lines"
            :key="line.number"
            :class="{ highlighted: reference && line.number >= reference.start_line && line.number <= reference.end_line }"
          >
            <span class="line-number" aria-hidden="true">{{ line.number }}</span>
            <code>{{ line.content || ' ' }}</code>
          </div>
        </div>
        <p v-else>此文档暂无可预览的正文。</p>
        <button
          v-if="!reference && lines.length < sourceLines.length"
          type="button"
          class="source-more"
          @click="visibleCount += pageSize"
        >
          继续加载 · 已显示 {{ lines.length }} / {{ sourceLines.length }} 行
        </button>
        <p v-if="reference && lines.length && reference.end_line > (lines.at(-1)?.number ?? 0)" class="source-note">
          此处仅显示引用附近的 {{ lines.length }} 行，完整内容请核对原件。
        </p>
        <p v-if="/\.(pdf|docx|html?)$/i.test(citation.filename)" class="source-note">
          行号对应提取文本，复杂表格和排版请核对原件。
        </p>
        <p v-if="sourceUrl" class="source-note">
          <a :href="sourceUrl" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">打开外部原网页 ↗</a><br>
          当前显示抓取快照，网页内容可能已变化。
          <span v-if="fetchedAt">抓取时间 {{ fetchedAt }}</span>
        </p>
        <details class="request-detail">
          <summary>文档修订</summary>
          <p v-if="reference">上传记录 <code>{{ reference.upload_id }}</code></p>
          <p>索引版本 <code>{{ citation.generation_id }}</code></p>
          <p v-if="sourceHash">快照哈希 <code>{{ sourceHash }}</code></p>
        </details>
      </template>
    </template>
  </aside>
</template>

<style scoped>
.source-panel {
  color: #1c2d28;
  background: white;
  font-size: 14px;
  overflow-wrap: anywhere;
}
.source-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 12px;
  border-bottom: 1px solid #e3eae7;
}
.source-heading h2 { margin: 0 auto 0 0; font-size: 16px; font-weight: 600; }
.source-heading button { border: 0; padding: 7px; border-radius: 6px; background: transparent; }
.source-close { display: grid; place-items: center; color: #526660; }
.source-heading button:hover, .source-more:hover { background: #eef6f2; }
.source-filename { font-size: 15px; line-height: 1.6; margin: 17px 0 6px; }
.source-location, .source-note, .request-detail {
  margin: 6px 0 12px;
  color: #60726c;
  line-height: 1.65;
  font-size: 12px;
}
.source-location span, .source-note span { display: block; }
.source-return, .source-note a, .source-more { color: #146451; font-weight: 500; }
.historical { font-size: 13px; color: #86580c; }
.source-lines {
  margin: 14px 0;
  padding: 5px 0;
  max-height: min(52dvh, 600px);
  overflow: auto;
  border: 1px solid #e3eae7;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.8;
}
.source-lines > div { display: flex; gap: 12px; padding: 6px 12px 6px 8px; }
.source-lines code { min-width: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; }
.line-number { flex: none; min-width: 2ch; text-align: right; font-variant-numeric: tabular-nums; user-select: none; color: #72817c; }
.highlighted { background: #eaf6f0; box-shadow: inset 3px 0 #146451; }
.highlighted .line-number { color: #146451; }
.source-more { width: 100%; margin: 0 0 8px; }
.request-detail summary { cursor: pointer; }
.request-detail p { margin: 6px 0; }
</style>
