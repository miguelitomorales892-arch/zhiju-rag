<script setup lang="ts">
import { ref } from 'vue'
import { ApiClient, errorMessage, type Account } from '../api/client'
const emit = defineEmits<{ login: [token: string, account: Account] }>()
const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')
async function login(): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await new ApiClient('', () => undefined).json<{ access_token: string }>(
      '/auth/login',
      {
        method: 'POST',
        body: JSON.stringify({ username: username.value, password: password.value }),
      },
    )
    if (typeof result.access_token !== 'string') throw new Error('登录响应无效')
    const account = await new ApiClient(result.access_token, () => undefined).json<Account>(
      '/auth/me',
    )
    emit('login', result.access_token, account)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    password.value = ''
    busy.value = false
  }
}
</script>

<template>
  <section class="login-layout">
    <div class="welcome">
      <p class="eyebrow">YOUR KNOWLEDGE, WITH EVIDENCE</p>
      <h1>让知识，<br />有据可循<span>。</span></h1>
      <p>从你的资料出发，找到答案，<br />也找到答案背后的依据。</p>
      <div class="welcome-note">上传资料 · 依据问答 · 原文核对</div>
    </div>
    <form class="panel login-card" @submit.prevent="login">
      <p class="eyebrow">知据工作区</p>
      <h2>登录你的知识空间</h2>
      <p class="muted">使用管理员分配的账号继续。</p>
      <label
        >用户名<input
          v-model="username"
          name="username"
          autocomplete="username"
          required
          minlength="3"
          maxlength="64"
          :disabled="busy"
      /></label>
      <label
        >密码<input
          v-model="password"
          name="password"
          type="password"
          autocomplete="current-password"
          required
          minlength="6"
          maxlength="128"
          :disabled="busy"
      /></label>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <button class="primary wide" :disabled="busy">{{ busy ? '正在登录…' : '进入工作区' }}</button>
      <p class="fine-print">账号会话仅在当前页面保留，刷新后需重新登录。</p>
    </form>
  </section>
</template>
