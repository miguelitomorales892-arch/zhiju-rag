import type { Citation } from './chat'

export interface SearchOptions {
  mode?: 'vector' | 'keyword' | 'hybrid'
  rerank?: boolean
  expand_context?: boolean
  project_tag?: string
  product_version?: string
  unknown_version?: boolean
  document_types?: ('txt' | 'markdown' | 'pdf' | 'docx' | 'html')[]
}
export interface SearchHit extends Omit<Citation, 'id'> {
  chunk_id: string
  document_type: string | null
  score: number
  score_kind: string
  vector_rank?: number | null
  keyword_rank?: number | null
  vector_score?: number | null
  keyword_score?: number | null
  retrieval_rank?: number | null
  rerank_rank?: number | null
  rerank_score?: number | null
  expanded?: boolean
}
export interface SearchResponse {
  results: SearchHit[]
  mode: string
  request_id: string
  elapsed_ms?: number
  timings?: Record<string, number>
  rerank_status?: string
  candidates?: SearchHit[]
  context?: {
    input_tokens_estimate: number
    evidence_tokens_estimate: number
    token_count_method: string
    dropped_duplicates: number
    truncated_fragments: number
  }
  context_preview?: Citation[]
}
