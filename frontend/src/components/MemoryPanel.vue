<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiClient, errorMessage } from '../api/client'

interface Memory { id: string; content: string; source: 'explicit' | 'auto' }
const props = defineProps<{ client: ApiClient }>()
const records = ref<Memory[]>([])
const enabled = ref<boolean | null>(null)
const input = ref('')
const editId = ref('')
const busy = ref(false)
const error = ref('')
const controller = new AbortController()
const { signal } = controller

async function operate(fn: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await fn() }
  catch (cause) { if (!signal.aborted) error.value = errorMessage(cause) }
  finally { if (!signal.aborted) busy.value = false }
}
async function load(): Promise<void> {
  const result = await props.client.json<{ auto_enabled: boolean; items: Memory[] }>('/memories', { signal })
  if (signal.aborted) return
  enabled.value = result.auto_enabled
  records.value = result.items
}
async function toggle(): Promise<void> {
  const result = await props.client.json<{ auto_enabled: boolean }>('/memories/settings', {
    method: 'PATCH', body: JSON.stringify({ auto_enabled: !enabled.value }), signal,
  })
  if (!signal.aborted) enabled.value = result.auto_enabled
}
function edit(item?: Memory): void {
  editId.value = item?.id ?? ''
  input.value = item?.content ?? ''
}
async function save(): Promise<void> {
  if (!input.value.trim()) return
  const path = editId.value ? '/memories/' + encodeURIComponent(editId.value) : '/memories'
  const item = await props.client.json<Memory>(path, {
    method: editId.value ? 'PATCH' : 'POST', signal, body: JSON.stringify({ content: input.value.trim() }),
  })
  if (signal.aborted) return
  records.value = [item, ...records.value.filter(old => old.id !== item.id)]
  edit()
}
async function remove(item: Memory): Promise<void> {
  if (!window.confirm('删除这条个人记忆？')) return
  await props.client.open('/memories/' + encodeURIComponent(item.id), { method: 'DELETE', signal })
  if (signal.aborted) return
  records.value = records.value.filter(old => old.id !== item.id)
  if (editId.value === item.id) edit()
}
onMounted(() => void operate(load))
onBeforeUnmount(() => controller.abort())
</script>
<template>
  <section class="private-panel" aria-label="个人记忆">
    <h3>我的个人记忆</h3>
    <p class="fine-print">自动提取本人表达的长期偏好或工作环境。关闭后仍可手动保存、纠正和删除。每条最多 240 字，请勿填写密码、密钥等敏感信息。</p>
    <div class="actions wrap">
      <button v-if="enabled !== null" :aria-pressed="enabled" :disabled="busy" @click="operate(toggle)">
        自动提取：{{ enabled ? '已开启' : '已关闭' }}
      </button>
      <button :disabled="busy" @click="operate(load)">刷新记忆</button>
    </div>
    <p v-if="busy" role="status" class="fine-print">正在同步…</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <template v-if="enabled !== null">
      <ul class="document-list">
        <li v-for="item in records" :key="item.id">
          <span>{{ item.content }}</span><span class="fine-print">{{ item.source === 'auto' ? '自动提取' : '本人保存' }}</span>
          <div class="actions"><button :disabled="busy" @click="edit(item)">纠正</button>
            <button :disabled="busy" @click="operate(() => remove(item))">删除记忆</button></div>
        </li>
      </ul>
      <p v-if="!records.length" class="fine-print">尚无已保存的个人记忆。</p>
      <form class="inline-form" @submit.prevent="operate(save)">
        <input v-model="input" aria-label="记忆内容" maxlength="240" placeholder="输入希望跨会话保留的信息" :disabled="busy" required>
        <button :disabled="busy || !input.trim()">{{ editId ? '保存纠正' : '添加记忆' }}</button>
        <button v-if="editId" type="button" :disabled="busy" @click="edit()">取消</button>
      </form>
    </template>
  </section>
</template>
