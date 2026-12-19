<script setup lang="ts">
import { ref } from 'vue'
import { ApiClient, errorMessage, passwordError, type Account } from '../api/client'

const emit = defineEmits<{ login: [account: Account] }>()
const client = new ApiClient('', () => undefined)
const registering = ref(false)
const username = ref('')
const password = ref('')
const confirmation = ref('')
const busy = ref(false)
const error = ref('')
const notice = ref('')
const showHelp = ref(false)

function switchMode(): void {
  registering.value = !registering.value
  password.value = ''
  confirmation.value = ''
  error.value = ''
  notice.value = ''
  showHelp.value = false
}
async function submit(): Promise<void> {
  if (busy.value) return
  notice.value = ''
  error.value = registering.value ? passwordError(password.value, confirmation.value) : ''
  if (error.value) return
  busy.value = true
  let registered = false
  try {
    const credentials = {
      method: 'POST',
      body: JSON.stringify({ username: username.value, password: password.value }),
    }
    if (registering.value) {
      await client.open('/auth/register', credentials)
      registered = true
    }
    await client.open('/auth/session', credentials)
    emit('login', await client.json<Account>('/auth/me'))
  } catch (cause) {
    if (registered) {
      switchMode()
      notice.value = '账号已注册，自动登录未完成。请使用刚才设置的密码登录。'
    }
    error.value = errorMessage(cause)
  } finally {
    password.value = ''
    confirmation.value = ''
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
    <form class="panel login-card" @submit.prevent="submit">
      <p class="eyebrow">知据工作区</p>
      <h2>{{ registering ? '注册账号' : '登录你的知识空间' }}</h2>
      <p v-if="notice" class="notice" role="status">{{ notice }}</p>
      <p v-else-if="registering" class="muted">注册成功后，你将以普通成员身份进入工作区。</p>
      <label>用户名
        <input v-model.trim="username" name="username" autocomplete="username" autocapitalize="none"
          required minlength="3" maxlength="64" pattern="[a-z][a-z0-9_]{2,63}"
          :aria-describedby="registering ? 'username-hint' : undefined"
          title="3～64 位小写字母、数字或下划线，以字母开头" :disabled="busy">
      </label>
      <p v-if="registering" id="username-hint" class="fine-print">3～64 位小写字母、数字或下划线，以字母开头。</p>
      <label>密码
        <input v-model="password" name="password" type="password"
          :autocomplete="registering ? 'new-password' : 'current-password'"
          :placeholder="registering ? '6～128 个字符' : ''" required minlength="6" maxlength="128" :disabled="busy">
      </label>
      <label v-if="registering">确认密码
        <input v-model="confirmation" name="confirmation" type="password" autocomplete="new-password"
          required minlength="6" maxlength="128" :disabled="busy">
      </label>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <button class="primary wide" :disabled="busy">
        {{ busy ? '请稍候…' : registering ? '注册并登录' : '进入工作区' }}
      </button>
      <div class="panel-heading account-links">
        <span class="fine-print">{{ registering ? '已有账号？' : '没有账号？' }}
          <button type="button" class="text-button" :disabled="busy" @click="switchMode">
            {{ registering ? '返回登录' : '注册账号' }}
          </button>
        </span>
        <button v-if="!registering" type="button" class="text-button" :aria-expanded="showHelp"
          @click="showHelp = !showHelp">忘记密码？</button>
      </div>
      <p v-if="showHelp" role="status" class="notice">
        请联系管理员重置密码。登录后，在右上角的「个人中心」修改密码。
      </p>
      <p class="fine-print">登录状态会自动保留。在共用设备上使用后，请退出登录。</p>
    </form>
  </section>
</template>

<style scoped>
#username-hint { margin-top: -12px; }
.account-links { margin-top: 14px; }
.account-links button { font-size: 14px; font-weight: 500; }
.login-card > p:last-child { margin-bottom: 0; }
</style>
