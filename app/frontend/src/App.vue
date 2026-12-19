<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ApiClient, ApiError, type Account } from './api/client'
import { checkHealth } from './api/health'
import type { SavedScope } from './api/conversations'
import type { SourceTarget } from './api/chat'
import { sourceLabel, type LibraryScope } from './api/knowledge'
import LoginPanel from './components/LoginPanel.vue'
import ProfilePanel from './components/ProfilePanel.vue'
import KnowledgePanel from './components/KnowledgePanel.vue'
import ChatPanel from './components/ChatPanel.vue'
import SourcePanel from './components/SourcePanel.vue'
import RetrievalPanel from './components/RetrievalPanel.vue'
import ModelConfigPanel from './components/ModelConfigPanel.vue'
import OperationsPanel from './components/OperationsPanel.vue'
import AdminDirectory from './components/AdminDirectory.vue'
import type { SearchOptions } from './api/retrieval'
const client = shallowRef<ApiClient | null>(null)
const account = ref<Account | null>(null)
const profileOpen = ref(false)
const sessionPending = ref(true)
const restoreRequest = new AbortController()
const knowledgePanel = ref<InstanceType<typeof KnowledgePanel> | null>(null)
const retrievalPanel = ref<InstanceType<typeof RetrievalPanel> | null>(null)
const chatPanel = ref<InstanceType<typeof ChatPanel> | null>(null)
const chatSidebar = ref<HTMLElement | null>(null)
type Workspace = 'chat' | 'search' | 'documents' | 'admin'
const view = ref<Workspace>('chat')
const management = computed(() => view.value === 'admin')
const scope = shallowRef<LibraryScope>({ ids: [], names: {} })
const source = ref<SourceTarget | null>(null)
const invalidation = ref(0)
const searchOptions = ref<SearchOptions>()
const sessionNotice = ref('')
const connection = ref('正在检查连接')
let healthRequest: AbortController | undefined
function clearSession(message = '登录已失效，请重新登录。'): void {
  profileOpen.value = false
  view.value = 'chat'
  client.value = null
  account.value = null
  source.value = null
  scope.value = { ids: [], names: {} }
  searchOptions.value = undefined
  sessionNotice.value = message
}
function login(user: Account): void {
  // 旧请求可能在切换账号后才返回401，只能清除发起它的那一份会话。
  const next = new ApiClient(user.id, () => {
    if (client.value === next) clearSession()
  })
  client.value = next
  account.value = user
  sessionNotice.value = ''
}
async function restoreSession(): Promise<void> {
  const signal = restoreRequest.signal
  try {
    const user = await new ApiClient('', () => undefined).json<Account>('/auth/me', { signal }, 5000)
    if (!signal.aborted) login(user)
  } catch (cause) {
    if (!signal.aborted && !(cause instanceof ApiError && cause.status === 401))
      sessionNotice.value = '暂时无法恢复登录，请检查连接或重新登录。'
  } finally {
    sessionPending.value = false
  }
}
async function logout(): Promise<void> {
  const current = client.value
  sessionPending.value = true
  clearSession('正在退出…')
  try {
    await current?.open('/auth/logout', { method: 'POST' })
    sessionNotice.value = '已退出。'
  } catch (cause) {
    sessionNotice.value = cause instanceof ApiError && cause.status === 401
      ? '登录已失效，请重新登录。'
      : '服务器未确认退出，刷新后可能仍然登录。请恢复连接后再次退出。'
  } finally {
    sessionPending.value = false
  }
}
function selectLibraries(next: LibraryScope): void {
  if (next.ids !== scope.value.ids) source.value = null
  scope.value = next
}
function navigate(destination: Workspace): void {
  if (view.value === destination) return
  source.value = null
  view.value = destination
  // 切换工具时只收起原文，保留各自输入、结果和进行中的问答。
  document.documentElement.scrollTop = 0
}
async function showFilters(): Promise<void> {
  navigate('search')
  await nextTick()
  retrievalPanel.value?.openFilters()
}
async function askFromSearch(query: string): Promise<void> {
  if (!chatPanel.value?.useQuery(query)) return
  navigate('chat')
  await nextTick()
  chatPanel.value?.focusQuestion()
}
function restoreScope(scope: SavedScope): boolean {
  const ids = scope.knowledge_base_ids ?? []
  if (!ids.length) return true
  const restored = knowledgePanel.value?.restoreLibraries(ids)
  retrievalPanel.value?.restoreOptions(scope.options ?? {})
  return !!restored
}
function invalidate(): void {
  source.value = null
  invalidation.value += 1
}
function recheckHistory(): void {
  source.value = null
  chatPanel.value?.refreshHistory()
}
function openSource(citation: SourceTarget): void {
  // 重复点击同一引用也发起新的授权读取，避免沿用已经删除来源的内存展示。
  source.value = { ...citation }
}
async function health(): Promise<void> {
  healthRequest?.abort()
  const controller = new AbortController()
  healthRequest = controller
  connection.value = '正在检查连接'
  try {
    await checkHealth(__API_BASE_PATH__, controller.signal)
    if (!controller.signal.aborted) connection.value = '服务连接正常'
  } catch {
    if (!controller.signal.aborted) connection.value = '暂时无法连接'
  }
}
onMounted(health)
onMounted(restoreSession)
onBeforeUnmount(() => {
  healthRequest?.abort()
  restoreRequest.abort()
})
</script>

<template>
  <div class="app-shell" :class="{ 'signed-in': account }">
    <header class="app-header">
      <a class="brand" href="/" aria-label="知据首页" @click.prevent="navigate('chat')">
        <svg aria-hidden="true" viewBox="0 0 36 36" width="36" height="36" fill="none">
          <rect width="36" height="36" rx="10" fill="#146451"/>
          <path d="M7 9.5c4.1 0 7.6 1.4 10 3.6v15c-2.7-2-6.4-3.4-10-3.4z" fill="#fff"/>
          <path d="M19 13c2.4-2.3 6-3.5 10-3.5v15.2c-3.5 0-7.3 1.4-10 3.4z" fill="#a1dfc3"/>
          <path d="M19 10C20 6 23 5 26 5c-.9 3-3.3 5-7 5Z" fill="#fff"/>
        </svg>
        知据 <span class="brand-en">ZHIJU</span>
      </a>
      <nav v-if="account" class="workspace-nav" aria-label="工作区导航">
        <button :aria-pressed="view === 'chat'" @click="navigate('chat')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 11.5A8.6 8.6 0 0 1 12 20a10 10 0 0 1-4-.9L3 21l1.5-5A8.7 8.7 0 1 1 20.5 11.5Z"/><path d="M8.5 10h7m-7 4h4"/></svg>
          知识问答
        </button>
        <button :aria-pressed="view === 'search'" @click="navigate('search')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/></svg>
          资料检索
        </button>
        <button :aria-pressed="view === 'documents'" @click="navigate('documents')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18"/></svg>
          文档管理
        </button>
        <button v-if="account.is_admin" :aria-pressed="management" @click="navigate('admin')">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h5m4 0h7M4 17h9m4 0h3"/><circle cx="11" cy="7" r="2.5"/><circle cx="15" cy="17" r="2.5"/></svg>
          管理与运行
        </button>
      </nav>
      <div class="header-right">
        <button
          class="connection-button"
          :class="{ online: connection === '服务连接正常' }"
          :aria-label="connection + '，点击重新检查'"
          :title="connection"
          data-testid="health"
          :disabled="connection === '正在检查连接'"
          @click="health"
        >
          <span class="connection-dot" aria-hidden="true"></span><span>{{ connection }}</span>
        </button>
        <template v-if="account">
          <button class="account-label" title="个人中心" aria-haspopup="dialog" @click="profileOpen = true">
            <svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>
            <span>{{ account.username }} · {{ account.is_admin ? '管理员' : '成员' }}</span>
            个人中心
          </button>
          <button class="text-button" @click="logout">退出</button>
        </template>
      </div>
    </header>
    <main>
      <p v-if="sessionNotice || sessionPending" class="session-notice" role="status">
        {{ sessionNotice || '正在恢复登录…' }}
      </p>
      <LoginPanel v-if="!client && !sessionPending" @login="login" />
      <template v-else-if="client && account">
        <ProfilePanel v-if="profileOpen" :account="account" :client="client"
          @close="profileOpen = false" @logout="logout"
          @password-changed="clearSession('密码已修改，所有设备已退出。请使用新密码登录。')" />
        <div v-if="management && account.is_admin" :key="account.id" class="management-layout">
          <AdminDirectory :client="client" :current-user-id="account.id" @visibility-change="recheckHistory" />
          <ModelConfigPanel :client="client" />
          <OperationsPanel :client="client" />
        </div>
        <div v-show="!management" :key="'workspace-' + account.id" class="rag-layout" :class="{ 'with-source': source }">
          <KnowledgePanel
            ref="knowledgePanel"
            :client="client"
            :admin="account.is_admin"
            :paused="management"
            :managing="view === 'documents'"
            @manage="navigate('documents')"
            @preview="openSource"
            @select="selectLibraries"
            @changed="invalidate"
          >
            <div v-show="view === 'chat'" ref="chatSidebar" class="chat-sidebar" />
          </KnowledgePanel>
          <div v-show="view !== 'documents'" class="work-panels">
            <RetrievalPanel
              v-show="view === 'search'"
              ref="retrievalPanel"
              :client="client"
              :chat-busy="chatPanel?.busy"
              :scope="scope"
              :admin="account.is_admin"
              :invalidation="invalidation"
              @options="searchOptions = $event"
              @source="openSource"
              @ask="askFromSearch"
              @clear="source = null"
            />
            <ChatPanel
              v-show="view === 'chat'"
              ref="chatPanel"
              :sidebar="chatSidebar"
              :restore-scope="restoreScope"
              :search-options="searchOptions"
              :client="client"
              :scope="scope"
              :invalidation="invalidation"
              @source="openSource"
              @filters="showFilters"
              @manage="navigate('documents')"
              @clear="source = null"
            />
          </div>
          <SourcePanel
            :client="client"
            :citation="source"
            :label="source && sourceLabel(scope, source)"
            @unavailable="invalidate"
            @close="source = null"
          />
        </div>
      </template>
    </main>
  </div>
</template>
