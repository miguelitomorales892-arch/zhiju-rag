<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ApiClient, type Account } from './api/client'
import { checkHealth } from './api/health'
import type { SavedScope } from './api/conversations'
import type { Citation } from './api/chat'
import LoginPanel from './components/LoginPanel.vue'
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
const knowledgePanel = ref<InstanceType<typeof KnowledgePanel> | null>(null)
const retrievalPanel = ref<InstanceType<typeof RetrievalPanel> | null>(null)
const chatPanel = ref<InstanceType<typeof ChatPanel> | null>(null)
const management = ref(false)
const library = ref('')
const libraryName = ref('')
const source = ref<Citation | null>(null)
const invalidation = ref(0)
const searchOptions = ref<SearchOptions>({})
const sessionNotice = ref('')
const connection = ref('正在检查连接')
let healthRequest: AbortController | undefined
function clearSession(): void {
  management.value = false
  client.value = null
  account.value = null
  source.value = null
  library.value = ''
  libraryName.value = ''
  searchOptions.value = {}
  sessionNotice.value = '登录已失效，请重新登录。'
}
function login(token: string, user: Account): void {
  // 旧请求可能在切换账号后才返回401，只能清除发起它的那一份会话。
  const next = new ApiClient(token, () => {
    if (client.value === next) clearSession()
  })
  client.value = next
  account.value = user
  sessionNotice.value = ''
}
async function logout(): Promise<void> {
  const current = client.value
  clearSession()
  sessionNotice.value = '已退出。'
  try {
    await current?.open('/auth/logout', { method: 'POST' })
  } catch {
    if (!client.value)
      sessionNotice.value = '已清除当前页面会话；服务器退出请求未完成。'
  }
}
function selectLibrary(id: string, name: string): void {
  library.value = id
  libraryName.value = name
  source.value = null
}
function restoreScope(scope: SavedScope): boolean {
  const ids = scope.knowledge_base_ids ?? []
  if (!ids.length) return true
  const restored = knowledgePanel.value?.restoreLibrary(ids.length === 1 ? ids[0] : '')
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
function openSource(citation: Citation): void {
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
onBeforeUnmount(() => healthRequest?.abort())
</script>

<template>
  <div class="app-shell">
    <header class="app-header">
      <a class="brand" href="/" aria-label="知据首页"
        ><span class="brand-symbol" aria-hidden="true">知</span>知据
        <span class="brand-en">ZHIJU</span></a
      >
      <div class="header-right">
        <button
          class="connection-button"
          data-testid="health"
          :disabled="connection === '正在检查连接'"
          @click="health"
        >
          {{ connection }}</button
        ><template v-if="account"
          ><span class="account-label"
            >{{ account.username }} ·
            {{ account.is_admin ? '管理员' : '成员' }}</span
          ><button class="text-button" @click="logout">退出</button></template
        >
      </div>
    </header>
    <main>
      <p v-if="sessionNotice" class="session-notice" role="status">
        {{ sessionNotice }}
      </p>
      <LoginPanel v-if="!client || !account" @login="login" /><template v-else
        ><div class="workspace-intro">
          <div>
            <p class="eyebrow">KNOWLEDGE WORKSPACE</p>
            <h1>从资料，到答案。</h1>
          </div>
          <p>选择范围，提出问题，核对每一处依据。</p>
        </div>
        <nav v-if="account.is_admin" class="workspace-nav" aria-label="工作区导航">
          <button :aria-pressed="!management" @click="management = false">资料与问答</button>
          <button :aria-pressed="management" @click="management = true">管理与运行</button>
        </nav>
        <div v-if="management && account.is_admin" :key="account.id" class="management-layout">
          <ModelConfigPanel :client="client" />
          <OperationsPanel :client="client" />
          <AdminDirectory :client="client" @visibility-change="recheckHistory" />
        </div>
        <div v-show="!management" :key="'workspace-' + account.id" class="rag-layout">
          <KnowledgePanel
            ref="knowledgePanel"
            :client="client"
            :admin="account.is_admin"
            :paused="management"
            @select="selectLibrary"
            @changed="invalidate"
          />
          <div class="work-panels">
            <RetrievalPanel
              ref="retrievalPanel"
              :client="client"
              :knowledge-base="library"
              :admin="account.is_admin"
              :invalidation="invalidation"
              @options="searchOptions = $event"
              @source="openSource"
              @clear="source = null"
            /><ChatPanel
              ref="chatPanel"
              :restore-scope="restoreScope"
              :search-options="searchOptions"
              :client="client"
              :knowledge-base="library"
              :library-name="libraryName"
              :invalidation="invalidation"
              @source="openSource"
              @clear="source = null"
            />
          </div>
          <SourcePanel
            :client="client"
            :citation="source"
            @unavailable="invalidate"
          /></div
      ></template>
    </main>
    <footer>知据 ZHIJU <span>让每一个答案，都有据可循。</span></footer>
  </div>
</template>
