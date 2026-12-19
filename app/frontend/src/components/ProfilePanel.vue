<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { errorMessage, passwordError, type Account, type ApiClient } from '../api/client'

const props = defineProps<{ client: ApiClient; account: Account }>()
const emit = defineEmits<{ close: []; logout: []; passwordChanged: [] }>()
const dialog = ref<HTMLDialogElement>()
const currentPassword = ref('')
const newPassword = ref('')
const confirmation = ref('')
const error = ref('')
const busy = ref(false)

onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())

async function changePassword(): Promise<void> {
  if (busy.value) return
  error.value = passwordError(newPassword.value, confirmation.value)
  if (error.value) return
  if (newPassword.value === currentPassword.value) {
    error.value = '新密码不能与当前密码相同。'
    return
  }
  busy.value = true
  try {
    await props.client.open('/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword.value, new_password: newPassword.value }),
    })
    emit('passwordChanged')
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    currentPassword.value = ''
    busy.value = false
  }
}
</script>

<template>
  <dialog ref="dialog" class="panel profile" aria-labelledby="profile-title" @cancel.prevent="!busy && emit('close')">
    <div class="panel-heading">
      <h2 id="profile-title">个人中心</h2>
      <button class="text-button" :disabled="busy" @click="emit('close')">关闭</button>
    </div>
    <div class="panel-heading identity">
      <div>
        <strong>{{ account.username }}</strong>
        <span class="fine-print">{{ account.is_admin ? '管理员' : '普通成员' }}</span>
      </div>
      <button :disabled="busy" @click="emit('logout')">退出登录</button>
    </div>
    <form @submit.prevent="changePassword">
      <h3>修改密码</h3>
      <input type="hidden" name="username" autocomplete="username" :value="account.username">
      <label>当前密码
        <input v-model="currentPassword" type="password" name="current_password" autocomplete="current-password"
          required minlength="6" maxlength="128" :disabled="busy">
      </label>
      <label>新密码
        <input v-model="newPassword" type="password" name="new_password" autocomplete="new-password"
          required minlength="6" maxlength="128" placeholder="6～128 个字符" :disabled="busy">
      </label>
      <label>确认新密码
        <input v-model="confirmation" type="password" name="confirmation" autocomplete="new-password"
          required minlength="6" maxlength="128" :disabled="busy">
      </label>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <p class="fine-print">修改后，所有设备都需要用新密码重新登录。</p>
      <button class="primary wide" :disabled="busy">{{ busy ? '正在保存…' : '保存新密码' }}</button>
    </form>
  </dialog>
</template>

<style scoped>
.profile { width: min(420px, 100% - 28px); color: var(--ink); box-shadow: 0 12px 60px #18392826; }
.profile::backdrop { background: #112c2459; }
.profile h2 { margin: 0; }
.identity { margin-top: 18px; padding: 14px; background: var(--tint); border-radius: 10px; }
.identity > div { flex: 1; min-width: 80px; overflow-wrap: anywhere; }
.identity span { display: block; margin-top: 3px; }
.profile label { margin: 12px 0; }
.profile input { font-size: 16px; }
</style>
