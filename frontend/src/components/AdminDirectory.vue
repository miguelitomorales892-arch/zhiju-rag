<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiClient, errorMessage } from '../api/client'
const props = defineProps<{ client: ApiClient }>()
const emit = defineEmits<{ visibilityChange: [] }>()
interface User {
  id: string
  username: string
  is_admin: boolean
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
    notice.value = '账号已创建。'
  }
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
    <ul class="operation-list">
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
        </div>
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
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" role="alert" class="error">{{ error }}</p>
  </section>
</template>
