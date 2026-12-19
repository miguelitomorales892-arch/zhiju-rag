<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
import FeedbackForm from './FeedbackForm.vue'
import ExecutionSummary from './ExecutionSummary.vue'
const props = defineProps<{ client: ApiClient; turnId: string }>()
const trace = ref<{ id: string; details: Record<string, unknown> } | null>(
    null,
  ),
  busy = ref(false),
  error = ref('')
const controller = new AbortController()
async function load(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const rows = await props.client.json<
      { id: string; details: Record<string, unknown> }[]
    >(`/operations/traces?turn_id=${props.turnId}&limit=1`, {
      signal: controller.signal,
    })
    if (!controller.signal.aborted) {
      trace.value = rows[0] ?? null
      if (!trace.value) error.value = '此轮没有运行记录或记录已过期。'
    }
  } catch (cause) {
    if (!controller.signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (!controller.signal.aborted) busy.value = false
  }
}
onBeforeUnmount(() => controller.abort())
</script>
<template>
  <div>
    <button :disabled="busy" @click="load">
      {{ busy ? '正在读取…' : '查看运行记录与反馈' }}</button
    ><template v-if="trace"
      ><ExecutionSummary :details="trace.details" /><FeedbackForm
        :client="client"
        :trace-id="trace.id"
    /></template>
    <p v-if="error" role="status">{{ error }}</p>
  </div>
</template>
