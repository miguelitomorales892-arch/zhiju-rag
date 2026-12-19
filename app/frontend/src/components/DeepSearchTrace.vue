<script setup lang="ts">
import type { Citation, DeepProgress } from '../api/chat'
import { scopeLabel, sourceLabel, type LibraryScope } from '../api/knowledge'
import type { SearchOptions } from '../api/retrieval'

defineProps<{
  progress: DeepProgress | null
  citations: Citation[]
  scope: LibraryScope
  options?: SearchOptions
  timedOut: boolean
}>()
const reasons = new Map(Object.entries({
  searching: '正在分步检索', complete: '已为各子问题找到候选证据',
  synthesize: '已有证据可进入综合回答',
  no_new_evidence: '继续检索未找到新证据', duplicate_query: '检测到重复查询',
  call_budget: '达到工具调用上限', round_budget: '达到检索轮数上限',
  token_budget: '达到查询文本预算', request_budget: '达到单次请求预算',
  daily_budget: '达到每日预算', tool_error: '检索工具执行失败',
}))
</script>

<template>
  <section class="private-panel deep-trace" aria-label="深入检索记录">
    <h3>深入检索记录</h3>
    <p>范围：{{ scopeLabel(scope) }} · 项目：{{ options?.project_tag || '不限' }} ·
      版本：{{ options?.unknown_version ? '仅未知版本' : options?.product_version || '不限' }} ·
      类型：{{ options?.document_types?.map(t => t.toUpperCase()).join('、') || '不限' }}</p>
    <p role="status">
      <template v-if="progress">已检索 {{ progress.rounds }} 轮，调用工具 {{ progress.tool_calls }} 次。</template>
      <template v-if="progress?.plannerCalls !== undefined">模型判断 {{ progress.plannerCalls }} 次。</template>
      {{ timedOut ? '已达到时间上限，回答未完成。' : progress && (reasons.get(progress.stop_reason) ?? '服务未说明停止原因') }}
    </p>
    <details v-if="progress && (progress.queryBytes !== undefined || progress.reservedTokens !== undefined || progress.plannerTokens !== undefined)">
      <summary>预算记录</summary>
      <p v-if="progress.queryBytes !== undefined && progress.queryByteBudget !== undefined">
        查询文本：{{ progress.queryBytes }} / {{ progress.queryByteBudget }} 字节
      </p>
      <p v-if="progress.reservedTokens !== undefined">最近记录的计费预留：{{ progress.reservedTokens }} token（估算）。</p>
      <p v-if="progress.plannerTokens !== undefined">规划模型返回的用量：{{ progress.plannerTokens }} token。</p>
    </details>
    <details v-if="progress?.queries.length">
      <summary>已检索的问题（{{ progress.queries.length }}）</summary>
      <ol><li v-for="(query, index) in progress.queries" :key="index">{{ query }}</li></ol>
    </details>
    <details v-if="citations.length">
      <summary>已取得的片段（{{ citations.length }}）</summary>
      <ul><li v-for="item in citations" :key="item.id">
        {{ sourceLabel(scope, item) }} · 第 {{ item.start_line }}–{{ item.end_line }} 行
        <p>{{ item.text }}</p>
      </li></ul>
    </details>
    <template v-if="progress?.unresolved.length">
      <p>尚待查证的问题</p>
      <ul><li v-for="(query, index) in progress.unresolved" :key="index">{{ query }}</li></ul>
    </template>
  </section>
</template>
