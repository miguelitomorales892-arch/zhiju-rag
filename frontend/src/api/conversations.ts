import type { Citation } from './chat'
import type { SearchOptions } from './retrieval'

export type Task = 'qa' | 'compare' | 'summary'
export interface TaskRange {
  task: Task
  deep_search?: boolean
  generation_ids: string[]
  product_versions: string[]
}
export interface SavedScope extends Partial<TaskRange> {
  knowledge_base_ids?: string[]
  options?: SearchOptions
}
export interface Conversation {
  id: string
  title: string
  scope: SavedScope
}
export interface Turn {
  id: string
  question: string
  retrieval_question: string
  answer: string
  status: string
  citations: Citation[]
  scope: SavedScope
}
export interface ComparisonSource {
  knowledge_base_id: string
  document_id: string
  generation_id: string
  filename: string
  product_version: string | null
  state: 'current' | 'historical'
  chunk_count: number
}
export const statusLabels: Record<string, string> = {
  answered: '依据资料回答', insufficient_evidence: '缺少依据',
  search_incomplete: '深入检索未完成',
  needs_clarification: '需要澄清', conflicting_evidence: '证据存在冲突',
  citation_invalid: '引用未通过校验', source_unavailable: '来源已不可用',
  memory_notice: '个人记忆回执', personal_memory: '来自本人的个人记忆',
  running: '尚未完成', cancelled: '已停止', failed: '回答失败', pending: '尚未完成',
}
export function emptyRange(): TaskRange {
  return { task: 'qa', generation_ids: [], product_versions: [] }
}
