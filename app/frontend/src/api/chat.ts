import type { TaskRange } from './conversations'
import type { SearchOptions } from './retrieval'
import type { ApiClient } from './client'

export interface Citation {
  id: string
  knowledge_base_id: string
  document_id: string
  generation_id: string
  upload_id: string
  filename: string
  text: string
  start_line: number
  end_line: number
  title_path: string[]
  product_version: string | null
}

/** 目录预览只需文档和版本标识。引用另有定位行、上传记录和上下文。 */
export type SourceTarget = Citation | Pick<Citation, 'document_id' | 'generation_id' | 'filename'>

export interface ChatEvent {
  event: string
  data: Record<string, unknown>
}

export interface DeepProgress {
  rounds: number
  tool_calls: number
  stop_reason: string
  queries: string[]
  unresolved: string[]
  queryBytes?: number
  queryByteBudget?: number
  reservedTokens?: number
  plannerCalls?: number
  plannerTokens?: number
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

/** 服务按阶段发送累计预留额，完成事件还包含生成回答的预留额。 */
export function totalReservedTokens(value: unknown): number | undefined {
  if (value === undefined) return undefined
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('深入检索预算格式无效')
  const amounts: unknown[] = Object.values(value)
  if (!amounts.every(isCount)) throw new Error('深入检索预算格式无效')
  return amounts.reduce((sum, amount) => sum + amount, 0)
}

/** 只接受公开执行记录中的字段，避免将服务端内部诊断当作检索步骤展示。 */
export function readDeepProgress(data: ChatEvent['data']): DeepProgress {
  const { rounds, tool_calls, stop_reason, queries, unresolved } = data
  const texts = (value: unknown): value is string[] =>
    Array.isArray(value) && value.every(item => typeof item === 'string')
  if (!isCount(rounds) || !isCount(tool_calls) || typeof stop_reason !== 'string' || !texts(queries) || !texts(unresolved))
    throw new Error('深入检索记录格式无效')
  const usage = data.planner_usage
  const plannerTokens = usage && typeof usage === 'object' && 'total_tokens' in usage
    ? usage.total_tokens : undefined
  return {
    rounds, tool_calls, stop_reason, queries, unresolved,
    queryBytes: isCount(data.query_bytes) ? data.query_bytes : undefined,
    queryByteBudget: isCount(data.query_byte_budget) ? data.query_byte_budget : undefined,
    reservedTokens: totalReservedTokens(data.reserved_tokens),
    plannerCalls: isCount(data.planner_calls) ? data.planner_calls : undefined,
    plannerTokens: isCount(plannerTokens) ? plannerTokens : undefined,
  }
}

/** fetch 支持 POST/鉴权；按完整 SSE 帧解析，TCP 分包不能成为字符或事件边界。 */
export async function* readChatEvents(
  response: Response,
): AsyncGenerator<ChatEvent> {
  if (!response.body) throw new Error('服务未返回回答流')
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let buffer = ''
  let ended = false
  let searchFrom = 0
  try {
    while (true) {
      const part = await reader.read()
      buffer += part.done
        ? decoder.decode()
        : decoder.decode(part.value, { stream: true })
      if (buffer.length > 262144) throw new Error('回答事件超过大小限制')
      // CRLF 可能跨两个网络包，完整帧前不单独转换末尾 CR。
      let boundary = /\r?\n\r?\n/.exec(buffer.slice(searchFrom))
      if (boundary) boundary.index += searchFrom
      while (boundary) {
        const frame = buffer.slice(0, boundary.index)
        buffer = buffer.slice(boundary.index + boundary[0].length)
        let event = ''
        const data: string[] = []
        for (const line of frame.split(/\r?\n/)) {
          if (line.startsWith('event:')) event = line.slice(6).trim()
          if (line.startsWith('data:'))
            data.push(line.slice(5).replace(/^ /, ''))
        }
        if (data.length) {
          if (
            !['start', 'status', 'evidence', 'delta', 'done', 'error'].includes(
              event,
            )
          )
            throw new Error('未知回答事件')
          const payload: unknown = JSON.parse(data.join('\n'))
          if (!payload || typeof payload !== 'object' || Array.isArray(payload))
            throw new Error('回答事件格式无效')
          if (ended) throw new Error('完成后仍收到回答事件')
          ended = event === 'done' || event === 'error'
          yield { event, data: payload as Record<string, unknown> }
        }
        boundary = /\r?\n\r?\n/.exec(buffer)
      }
      searchFrom = Math.max(0, buffer.length - 3)
      if (part.done) break
    }
    if (!ended) throw new Error('连接意外中断，回答未完成')
    if (buffer.trim()) throw new Error('回答流包含不完整事件')
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}

export async function* ask(
  client: ApiClient,
  question: string,
  knowledgeBaseIds: string[],
  signal: AbortSignal,
  options?: SearchOptions,
  context?: Partial<TaskRange> & { conversation_id?: string },
): AsyncGenerator<ChatEvent> {
  const response = await client.open(
    '/chat/stream',
    {
      method: 'POST',
      body: JSON.stringify({
        question,
        knowledge_base_ids: knowledgeBaseIds,
        options,
        ...context,
      }),
      signal,
    },
    180000,
  )
  yield* readChatEvents(response)
}
