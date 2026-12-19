<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiClient, errorMessage, passwordError, type Account } from '../api/client'
const props = defineProps<{ client: ApiClient; currentUserId: string }>()
const emit = defineEmits<{ visibilityChange: [] }>()
interface User extends Account {
  is_active: boolean
}
interface Library {
  id: string
  name: string
  status: string
  description: string
  project_tag: string | null
  default_product_version: string | null
}
const users = ref<User[]>([]),
  libraries = ref<Library[]>([]),
  username = ref(''),
  password = ref(''),
  administrator = ref(false),
  busy = ref(false),
  error = ref(''),
  notice = ref(''),
  offset = ref(0),
  libraryOffset = ref(0)
const resetDraft = ref<{ id: string; password: string; confirmation: string; error: string }>()
const controller = new AbortController(),
  signal = controller.signal
async function action(fn: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await fn()
  } catch (cause) {
    if (!signal.aborted) error.value = errorMessage(cause)
  } finally {
    if (!signal.aborted) busy.value = false
  }
}
async function load(): Promise<void> {
  const [u, k] = await Promise.all([
    props.client.json<User[]>(`/users?offset=${offset.value}&limit=50`, {
      signal,
    }),
    props.client.json<Library[]>(
      `/knowledge-bases?offset=${libraryOffset.value}&limit=50`,
      { signal },
    ),
  ])
  if (!signal.aborted) {
    resetDraft.value = undefined
    users.value = u
    libraries.value = k
  }
}
async function create(): Promise<void> {
  const value = password.value
  password.value = ''
  await props.client.json('/users', {
    method: 'POST',
    signal,
    body: JSON.stringify({
      username: username.value,
      password: value,
      is_admin: administrator.value,
    }),
  })
  await load()
  if (!signal.aborted) {
    username.value = ''
    administrator.value = false
    notice.value = '账号已创建。'
  }
}
function toggleReset(id: string): void {
  resetDraft.value = resetDraft.value?.id === id
    ? undefined
    : { id, password: '', confirmation: '', error: '' }
}
async function resetPassword(user: User): Promise<void> {
  const draft = resetDraft.value
  if (!draft || draft.id !== user.id || user.id === props.currentUserId) return
  draft.error = passwordError(draft.password, draft.confirmation)
  if (draft.error) return
  const body = JSON.stringify({ new_password: draft.password })
  draft.password = ''
  draft.confirmation = ''
  await props.client.open(`/users/${user.id}/reset-password`, {
    method: 'POST',
    signal,
    body,
  })
  resetDraft.value = undefined
  notice.value = `已重置「${user.username}」的密码，对方需要重新登录。`
}
async function changeUser(user: User, changes: Partial<User>): Promise<void> {
  await props.client.json(`/users/${user.id}`, {
    method: 'PATCH',
    signal,
    body: JSON.stringify(changes),
  })
  await load()
}
async function saveLibrary(item: Library, status = item.status): Promise<void> {
  await props.client.json(`/knowledge-bases/${item.id}`, {
    method: 'PATCH',
    signal,
    body: JSON.stringify({
      name: item.name,
      description: item.description,
      project_tag: item.project_tag,
      default_product_version: item.default_product_version,
      status,
    }),
  })
  if (!signal.aborted && status !== item.status) emit('visibilityChange')
  await load()
  if (!signal.aborted)
    notice.value = '知识库已更新；返回工作区时会重新读取目录。'
}
async function page(kind: 'users' | 'libraries', delta: number): Promise<void> {
  if (kind === 'users') offset.value += delta
  else libraryOffset.value += delta
  await load()
}
onMounted(() => void action(load))
onBeforeUnmount(() => controller.abort())
</script>
<template>
  <section class="panel" aria-label="账号与知识库管理">
    <div class="panel-heading">
      <h2>账号与知识库</h2>
      <button :disabled="busy" @click="action(load)">刷新目录</button>
    </div>
    <p v-if="notice" role="status" class="notice">{{ notice }}</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
    <h3>账号管理</h3>
    <details>
      <summary>创建账号</summary>
      <form @submit.prevent="action(create)">
        <fieldset :disabled="busy">
          <legend>新账号</legend>
          <div class="config-grid">
            <label
              >账号名称<input
                v-model="username"
                required
                pattern="[a-z][a-z0-9_]{2,63}"
                autocomplete="off" /></label
            ><label
              >初始密码<input
                v-model="password"
                type="password"
                required
                minlength="6"
                maxlength="128"
                autocomplete="new-password"
            /></label>
          </div>
          <label class="check"
            ><input v-model="administrator" type="checkbox" />管理员</label
          ><button>创建账号</button>
        </fieldset>
      </form>
    </details>
    <ul class="operation-list" aria-label="账号列表">
      <li v-for="user in users" :key="user.id">
        <span
          >{{ user.username }} · {{ user.is_admin ? '管理员' : '成员' }} ·
          {{ user.is_active ? '启用' : '停用' }}</span
        >
        <div class="actions wrap">
          <button
            :disabled="busy"
            @click="
              action(() => changeUser(user, { is_active: !user.is_active }))
            "
          >
            {{ user.is_active ? '停用' : '启用' }}</button
          ><button
            :disabled="busy"
            @click="
              action(() => changeUser(user, { is_admin: !user.is_admin }))
            "
          >
            {{ user.is_admin ? '设为成员' : '设为管理员' }}
          </button>
          <button
            v-if="user.id !== currentUserId"
            :disabled="busy"
            :aria-expanded="resetDraft?.id === user.id"
            @click="toggleReset(user.id)"
          >重置密码</button>
        </div>
        <form v-if="resetDraft?.id === user.id" class="wide" @submit.prevent="action(() => resetPassword(user))">
          <fieldset :disabled="busy">
            <legend>重置「{{ user.username }}」的密码</legend>
            <div class="config-grid">
              <label>新密码
                <input v-model="resetDraft.password" type="password" autocomplete="new-password"
                  minlength="6" maxlength="128" required placeholder="6～128 个字符">
              </label>
              <label>确认新密码
                <input v-model="resetDraft.confirmation" type="password" autocomplete="new-password"
                  minlength="6" maxlength="128" required>
              </label>
            </div>
            <p class="fine-print">重置将使该账号在所有设备上退出登录。</p>
            <p v-if="resetDraft.error" role="alert" class="error">{{ resetDraft.error }}</p>
            <div class="actions">
              <button class="primary">确认重置</button>
              <button type="button" @click="resetDraft = undefined">取消</button>
            </div>
          </fieldset>
        </form>
      </li>
    </ul>
    <p class="fine-print">
      不能停用或降级最后一个启用管理员。权限变更由服务端立即检查。
    </p>
    <div class="actions">
      <button
        :disabled="busy || !offset"
        @click="action(() => page('users', -50))"
      >
        账号上一页</button
      ><button
        :disabled="busy || users.length < 50"
        @click="action(() => page('users', 50))"
      >
        账号下一页
      </button>
    </div>
    <h3>知识库设置</h3>
    <p v-if="!libraries.length">暂无知识库，请在工作区创建。</p>
    <details v-for="library in libraries" :key="library.id">
      <summary>
        {{ library.name }} ·
        {{ library.status === 'active' ? '开放' : '已归档' }}
      </summary>
      <form @submit.prevent="action(() => saveLibrary(library))">
        <fieldset :disabled="busy">
          <legend>库信息</legend>
          <label
            >名称<input
              v-model="library.name"
              required
              maxlength="100" /></label
          ><label
            >说明<textarea v-model="library.description" maxlength="1000" />
          </label>
          <div class="config-grid">
            <label
              >项目标记<input
                v-model="library.project_tag"
                maxlength="100" /></label
            ><label
              >默认产品版本<input
                v-model="library.default_product_version"
                maxlength="100"
            /></label>
          </div>
          <div class="actions wrap">
            <button>保存信息</button
            ><button
              type="button"
              @click="
                action(() =>
                  saveLibrary(
                    library,
                    library.status === 'active' ? 'archived' : 'active',
                  ),
                )
              "
            >
              {{ library.status === 'active' ? '归档知识库' : '恢复开放' }}
            </button>
          </div>
        </fieldset>
      </form>
    </details>
    <div class="actions">
      <button
        :disabled="busy || !libraryOffset"
        @click="action(() => page('libraries', -50))"
      >
        知识库上一页</button
      ><button
        :disabled="busy || libraries.length < 50"
        @click="action(() => page('libraries', 50))"
      >
        知识库下一页
      </button>
    </div>
    <p v-if="busy" role="status">正在处理…</p>
  </section>
</template>

<style scoped>
.operation-list span, legend { overflow-wrap: anywhere; }
</style>
