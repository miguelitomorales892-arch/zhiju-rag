export interface Account {
  id: string
  username: string
  is_admin: boolean
  created_at?: string
}

export function passwordError(password: string, confirmation: string): string {
  const length = Array.from(password).length
  if (length < 6 || length > 128) return '密码长度应为 6 至 128 个字符。'
  if (!password.trim() || /[\p{C}\p{Z}]/u.test(password.replaceAll(' ', '')))
    return '密码不能全为空格或包含不可见字符。'
  return password === confirmation ? '' : '两次输入的密码不一致。'
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export class ApiClient {
  constructor(
    private readonly accountId: string,
    private readonly expired: () => void,
  ) {}

  sessionExpired(): void {
    this.expired()
  }

  async open(path: string, init: RequestInit = {}, timeoutMs = 20000): Promise<Response> {
    const headers = new Headers(init.headers)
    // 登录凭据由浏览器通过 HttpOnly Cookie 携带，账号 ID 仅用于识别旧标签页。
    headers.set('X-Zhiju-Client', 'web')
    if (this.accountId) headers.set('X-Zhiju-Account', this.accountId)
    if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
    const signals = [AbortSignal.timeout(timeoutMs)]
    if (init.signal) signals.push(init.signal)
    const response = await fetch(`${__API_BASE_PATH__}${path}`, {
      ...init,
      credentials: 'same-origin',
      headers,
      signal: AbortSignal.any(signals),
      cache: 'no-store',
    })
    if (response.status === 401) this.expired()
    if (!response.ok) {
      let message = `请求失败（${response.status}）`
      try {
        const body = await response.json()
        if (typeof body.detail === 'string') message = body.detail
      } catch {
        /* 不能把上游 HTML 错误页展示为应用内容。 */
      }
      const requestId = response.headers.get('X-Request-ID')
      throw new ApiError(response.status, requestId ? `${message}（请求 ${requestId}）` : message)
    }
    return response
  }

  async json<T>(path: string, init: RequestInit = {}, timeoutMs?: number): Promise<T> {
    const response = await this.open(path, init, timeoutMs)
    return response.status === 204 ? (undefined as T) : (response.json() as Promise<T>)
  }

  /** 目录需完整读取后再按状态筛选，偏移量始终依据原始结果。 */
  async listAll<T>(path: string, signal: AbortSignal): Promise<T[]> {
    const items: T[] = []
    const limit = 100
    while (true) {
      const page = await this.json<T[]>(`${path}?offset=${items.length}&limit=${limit}`, { signal })
      items.push(...page)
      if (page.length < limit) return items
    }
  }
}

export function errorMessage(error: unknown): string {
  if (error instanceof DOMException && error.name === 'TimeoutError')
    return '请求超时，请稍后重试。'
  if (error instanceof TypeError) return '无法连接服务，请检查连接后重试。'
  return error instanceof Error ? error.message : '操作失败，请重试。'
}
