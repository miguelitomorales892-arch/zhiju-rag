<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
const props = defineProps<{ client: ApiClient; knowledgeBaseId: string }>()
const emit = defineEmits<{ changed: [] }>()
const url = ref('')
const version = ref('')
const busy = ref(false)
const notice = ref('')
const error = ref('')
let active: AbortController | undefined
function reset(): void { active?.abort(); busy.value = false; notice.value = ''; error.value = '' }
watch(() => props.knowledgeBaseId, reset)
onBeforeUnmount(reset)
async function preview(): Promise<void> {
  if (busy.value || !props.knowledgeBaseId) return
  reset()
  busy.value = true
  const controller = new AbortController()
  active = controller
  try {
    const response = await props.client.open(`/knowledge-bases/${props.knowledgeBaseId}/url-preview`, { method: 'POST', signal: controller.signal, body: JSON.stringify({ url: url.value.trim(), product_version: version.value.trim() || null }) }, 60000)
    const result = await response.json() as { unchanged: boolean }
    if (controller.signal.aborted) return
    notice.value = result.unchanged ? '内容未变化，已保留现有快照。' : '网页预览已生成，请在下方查看提取文本，确认保存快照后再建立索引。'
    emit('changed')
  } catch (cause) { if (!controller.signal.aborted) error.value = errorMessage(cause) }
  finally { if (active === controller) busy.value = false }
}
</script>
<template>
  <form class="url-import" @submit.prevent="preview">
    <label>官方文档网址<input v-model="url" type="url" required maxlength="2048" placeholder="https://…" aria-label="官方文档网址" /></label>
    <input v-model="version" maxlength="100" placeholder="产品版本（可选）" aria-label="网页产品版本" />
    <button :disabled="busy || !knowledgeBaseId">{{ busy ? '正在抓取网页…' : '抓取单页并预览' }}</button>
    <p class="fine-print">仅支持允许域名下的公开 HTTPS 静态页面，不访问登录页面或递归抓取。</p>
    <p v-if="notice" role="status" class="notice">{{ notice }}</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
  </form>
</template>
<style scoped>.url-import { display: grid; gap: 0.5rem; margin: 1rem 0; }.url-import input { width: 100%; min-width: 0; box-sizing: border-box; }</style>
