<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
const props = defineProps<{ client: ApiClient; traceId: string }>()
const category = ref('missing'),
  comment = ref(''),
  notice = ref(''),
  error = ref(''),
  busy = ref(false)
let request: AbortController | undefined
watch(
  () => props.traceId,
  () => {
    request?.abort()
    category.value = 'missing'
    comment.value = ''
    notice.value = ''
    error.value = ''
    busy.value = false
  },
)
async function submit(): Promise<void> {
  if (busy.value || !props.traceId) return
  const controller = new AbortController()
  request = controller
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await props.client.json('/operations/feedback', {
      method: 'POST',
      signal: controller.signal,
      body: JSON.stringify({
        trace_id: props.traceId,
        category: category.value,
        comment: comment.value,
      }),
    })
    if (!controller.signal.aborted)
      notice.value = '反馈已提交人工处理；再次提交会更新此条意见。'
  } catch (cause) {
    if (!controller.signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (request === controller) busy.value = false
  }
}
onBeforeUnmount(() => request?.abort())
</script>
<template>
  <details class="feedback-form">
    <summary>反馈这次回答</summary>
    <p class="fine-print">
      意见会交给管理员人工处理，并关联本次配置和运行记录。不会自动加入知识库；请勿填写密码或私人资料。
    </p>
    <form @submit.prevent="submit">
      <label
        >问题类型<select v-model="category" :disabled="busy">
          <option value="missing">没找到资料</option>
          <option value="answer">答案错误</option>
          <option value="citation">引用错误</option>
          <option value="version">版本错误</option>
          <option value="other">其他</option>
        </select></label
      ><label
        >补充意见<textarea
          v-model="comment"
          maxlength="1000"
          rows="2"
          :disabled="busy"
        />
      </label>
      <button :disabled="busy || !traceId">
        {{ busy ? '正在提交…' : '提交反馈' }}
      </button>
    </form>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </details>
</template>
