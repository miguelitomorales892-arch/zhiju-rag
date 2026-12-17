export interface KnowledgeBase {
  id: string
  name: string
  status: string
}

/** 只向服务端发送选中的 ID。名称目录也用于标识历史会话中其他库的引用。 */
export interface LibraryScope {
  ids: string[]
  names: Record<string, string>
}

export function scopeLabel(scope: LibraryScope, ids = scope.ids): string {
  return ids.map(id => scope.names[id] ?? id).join('、')
}

export function sourceLabel(scope: LibraryScope, file: { knowledge_base_id?: string; filename: string }): string {
  const id = file.knowledge_base_id
  if (!id || (scope.ids.length === 1 && id === scope.ids[0])) return file.filename
  return `${scope.names[id] ?? id} · ${file.filename}`
}

export interface KnowledgeBaseStats {
  document_count: number
  searchable_count: number
  processing_count: number
  failed_count: number
}
export interface Upload {
  auto_index_pending?: boolean
  index_status?: string | null
  source_url?: string | null
  final_url?: string | null
  source_title?: string | null
  source_version?: string | null
  fetched_at?: string | null
  content_hash?: string
  processing_version?: number
  parse_mode?: string
  parse_report?: { pages?: { page: number; min_score?: number | null; warnings: string[] }[] } | null
  quality_reviewed_by?: string | null
  id: string
  original_name: string
  status: string
  error_code: string | null
}
export interface Generation {
  requires_lexical_rebuild: boolean
  product_version: string | null
  lexical_version: string | null
  id: string
  upload_id: string
  document_id: string
  status: string
  error_code: string | null
}
export interface DocumentRecord {
  id: string
  name: string
  current_generation_id: string | null
}
export interface UploadResult {
  filename: string
  upload: Upload | null
  error: string | null
}

const labels: Record<string, string> = {
  pending: '待审批',
  pending_review: '待审批',
  approved: '已批准',
  rejected: '已拒绝',
  queued: '排队中',
  processing: '解析中',
  parsed: '已解析，待索引',
  needs_review: 'OCR 已提取，待质量复核',
  url_preview: '网页已提取，待确认快照',
  cancelled: '已取消',
  failed: '失败，可重试',
  building: '索引构建中',
  published: '已就绪，可提问',
  retired: '旧代次',
  deleting: '正在清理',
  delete_failed: '清理失败，将重试',
  deleted: '已删除',
}
export function stateLabel(state: string): string {
  return labels[state] ?? state
}
