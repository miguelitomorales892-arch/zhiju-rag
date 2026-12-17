<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import { sourceLabel, type LibraryScope } from '../api/knowledge'
import { type ComparisonSource, type TaskRange, type Task } from '../api/conversations'

const props = defineProps<{ client: ApiClient; scope: LibraryScope; invalidation: number }>()
const range = defineModel<TaskRange>({ required: true })
const emit = defineEmits<{ ready: [value: boolean, generationIds: string[]] }>()
const sources = ref<ComparisonSource[]>([])
const loading = ref(false)
const error = ref('')
const retry = ref(0)
const versions = computed(() => [...new Set(sources.value.flatMap(s => s.product_version ? [s.product_version] : []))])
const selected = computed(() => sources.value.filter(s => range.value.generation_ids.includes(s.generation_id)
  || (s.product_version !== null && range.value.product_versions.includes(s.product_version))))
const unavailable = computed(() => range.value.generation_ids.some(id => !sources.value.some(s => s.generation_id === id))
  || range.value.product_versions.some(version => !versions.value.includes(version)))
const enough = computed(() => selected.value.length >= (range.value.task === 'compare' ? 2 : 1) && selected.value.length <= 8)
const ready = computed(() => range.value.task === 'qa' || (!loading.value && !error.value && enough.value && !unavailable.value))
const generationIds = computed(() => range.value.product_versions.length
  ? selected.value.map(s => s.generation_id)
  : range.value.generation_ids)
watch([ready, generationIds], ([canSubmit, ids]) => emit('ready', canSubmit, ids), { immediate: true })

watch([() => props.client, () => props.scope.ids, () => range.value.task !== 'qa', () => props.invalidation, retry],
  async ([client, ids, scoped], _, onCleanup) => {
    sources.value = []
    error.value = ''
    loading.value = false
    if (!scoped || !ids.length) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    loading.value = true
    try {
      // 只在比较或摘要时逐库加载，避免并发请求过多或提供不完整的版本组。
      const all: ComparisonSource[] = []
      for (const id of ids) {
        const items = await client.listAll<ComparisonSource>(
          `/knowledge-bases/${encodeURIComponent(id)}/comparison-sources`,
          controller.signal,
        )
        if (controller.signal.aborted) return
        all.push(...items)
      }
      sources.value = all
    } catch (cause) {
      if (!controller.signal.aborted) error.value = errorMessage(cause)
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, { immediate: true })

function changeTask(event: Event): void {
  const mode = (event.target as HTMLSelectElement).value as Task | 'deep_search'
  range.value = {
    task: mode === 'deep_search' ? 'qa' : mode, deep_search: mode === 'deep_search',
    generation_ids: [], product_versions: [],
  }
}
// 版本按钮只在目录读完后启用，保存精确的代次，避免将来同一版本新增文档造成静默扩围。
function toggle(ids: string[]): void {
  const next = new Set(selected.value.map(s => s.generation_id))
  const remove = ids.every(id => next.has(id))
  for (const id of ids) {
    if (remove) next.delete(id)
    else next.add(id)
  }
  range.value = { ...range.value, generation_ids: [...next], product_versions: [] }
}
function byVersion(version: string): string[] {
  return sources.value.filter(s => s.product_version === version).map(s => s.generation_id)
}
</script>
<template>
  <div class="task-selector">
    <select :value="range.deep_search ? 'deep_search' : range.task" aria-label="任务类型" @change="changeTask">
      <option value="qa">依据问答</option><option value="deep_search">深入检索</option>
      <option value="compare">文档与版本比较</option><option value="summary">限定范围摘要</option>
    </select>
    <slot />
  </div>
  <p v-if="range.deep_search" class="notice">适合需要多处查证的问题。系统将在当前知识库和筛选范围内分步检索，可随时停止。</p>
  <section v-if="range.task !== 'qa'" class="scope-choices" aria-label="任务资料范围">
    <p class="fine-print">按已选文档的完整代次处理。选择{{ range.task === 'compare' ? ' 2–8 ' : ' 1–8 ' }}项文档代次。可按产品版本整组选取。</p>
    <p v-if="loading" role="status">正在核对可用代次…</p>
    <p v-else-if="error" role="alert" class="error">{{ error }} <button @click="retry++">重试</button></p>
    <template v-else>
      <p v-if="unavailable" role="alert" class="error">原范围包含不可用的代次或版本，请重新选择。</p>
      <p v-if="!sources.length" class="muted">当前没有可用来源。</p>
      <div class="actions wrap">
        <button v-for="version in versions" :key="version"
          :aria-pressed="byVersion(version).every(id => selected.some(s => s.generation_id === id))"
          @click="toggle(byVersion(version))">版本 {{ version }}</button>
      </div>
      <label v-for="s in sources" :key="s.generation_id" class="check-option">
        <input type="checkbox" :checked="selected.some(item => item.generation_id === s.generation_id)"
          @change="toggle([s.generation_id])">
        {{ sourceLabel(scope, s) }} · {{ s.product_version ?? '未知版本' }} · {{ s.state === 'historical' ? '历史代次' : '当前代次' }}
        · {{ s.generation_id.slice(0, 8) }} · {{ s.chunk_count }} 段
      </label>
      <p class="fine-print" role="status">已选 {{ selected.length }} 项<span v-if="selected.length > 8">，请缩小至最多 8 项</span>。</p>
    </template>
  </section>
</template>
