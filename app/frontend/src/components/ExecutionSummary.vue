<script setup lang="ts">
defineProps<{ details: Record<string, unknown> }>()
function tokens(value: unknown): string {
  if (
    value &&
    typeof value === 'object' &&
    'total_tokens' in value &&
    typeof value.total_tokens === 'number'
  )
    return String(value.total_tokens)
  return '未知'
}
</script>
<template>
  <dl class="execution-summary">
    <div>
      <dt>状态 / 阶段</dt>
      <dd>{{ details.status }} / {{ details.stage }}</dd>
    </div>
    <div>
      <dt>耗时</dt>
      <dd>
        {{
          typeof details.total_ms === 'number'
            ? `${(details.total_ms / 1000).toFixed(2)} 秒`
            : '未知'
        }}
      </dd>
    </div>
    <div>
      <dt>回答用量</dt>
      <dd>{{ tokens(details.usage) }} token</dd>
    </div>
    <div>
      <dt>重排用量</dt>
      <dd>{{ tokens(details.rerank_usage) }} token</dd>
    </div>
    <div>
      <dt>费用</dt>
      <dd>未知（以服务商账单为准）</dd>
    </div>
    <div>
      <dt>配置的回答模型</dt>
      <dd>{{ details.model || '未配置' }}</dd>
    </div>
    <div>
      <dt>配置版本</dt>
      <dd>
        <code>{{ details.config_version }}</code>
      </dd>
    </div>
    <div>
      <dt>证据数量</dt>
      <dd>{{ details.evidence_count ?? '未知' }}</dd>
    </div>
    <div v-if="details.error_type">
      <dt>错误类型</dt>
      <dd>{{ details.error_type }}</dd>
    </div>
  </dl>
</template>
