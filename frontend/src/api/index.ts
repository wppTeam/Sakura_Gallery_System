/**
 * Axios 请求封装
 *
 * 包含 Token 自动刷新、全局错误处理等功能。
 *
 * 注意：响应拦截器返回 response.data（已解包），
 * 因此 request.get<T>() 实际返回 Promise<T>，而非 Promise<AxiosResponse<T>>。
 */
import { getAccessToken, getRefreshToken, setTokens, clearTokens } from '../utils/authToken'
import axios, { type AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import type { ApiError } from '../types/api'

type RequestFn = {
  <T = any>(config: any): Promise<T>
  get<T = any>(url: string, config?: any): Promise<T>
  post<T = any>(url: string, data?: any, config?: any): Promise<T>
  put<T = any>(url: string, data?: any, config?: any): Promise<T>
  patch<T = any>(url: string, data?: any, config?: any): Promise<T>
  delete<T = any>(url: string, config?: any): Promise<T>
}

// 全局错误处理器(在App.vue中设置)
/** 查询参数值：布尔值按 "true"/"false" 序列化（axios 原生也能处理，这里收口类型与空值） */
export type QueryValue = string | number | boolean | null | undefined

/** 序列化 GET 查询参数：跳过 null/undefined/空串，布尔值转字符串 */
export function encodeQueryParams(
  query: object,
): Record<string, string | number> {
  const source = query as Record<string, QueryValue>
  const out: Record<string, string | number> = {}
  for (const [key, value] of Object.entries(source)) {
    if (value === undefined || value === null || value === '') continue
    out[key] = typeof value === 'boolean' ? (value ? 'true' : 'false') : value
  }
  return out
}

let globalErrorHandler: ((message: string, type: 'error' | 'warning' | 'info') => void) | null = null

export function setGlobalErrorHandler(handler: (message: string, type: 'error' | 'warning' | 'info') => void) {
  globalErrorHandler = handler
}

// ────────────────────────────────────────────────────────────
// 匿名公开 GET 响应缓存（重访零等待）
//   首页/探索/专题等公开接口在跳转往返时被反复重拉，每次经 Cloudflare Tunnel
//   回环 ~2s。这里对「不带 Authorization 的 GET」按 URL+参数缓存响应 60s，命中
//   时用 axios adapter 短路、不发网络请求，视图无需改动即可瞬时复用。语义与后端
//   nginx 微缓存一致：带 token 的请求（响应随登录态变化）一律不缓存。
// ────────────────────────────────────────────────────────────
const PUBLIC_GET_TTL_MS = 60_000
const PUBLIC_GET_CACHE_MAX = 120
const publicGetCache = new Map<string, { data: any; expires: number }>()

function publicGetCacheKey(config: any): string {
  const params = config.params || {}
  const query = Object.keys(params)
    .sort()
    .map((k) => `${k}=${params[k]}`)
    .join('&')
  return `${config.url}|${query}`
}

function isAnonymousGet(config: any): boolean {
  const method = String(config.method || 'get').toLowerCase()
  // 与请求拦截器加 Authorization 的条件一致：无 token 才是匿名公开请求。
  // 带 token 的响应随登录态变化（如 is_favorited），绝不能进共享缓存。
  const hasToken = !!config.headers?.Authorization || !!getAccessToken()
  return method === 'get' && !hasToken && !config.__fromCache
}

function readPublicGetCache(key: string): any | undefined {
  const hit = publicGetCache.get(key)
  if (!hit) return undefined
  if (Date.now() >= hit.expires) {
    publicGetCache.delete(key)
    return undefined
  }
  return hit.data
}

function writePublicGetCache(key: string, data: any) {
  publicGetCache.set(key, { data, expires: Date.now() + PUBLIC_GET_TTL_MS })
  if (publicGetCache.size > PUBLIC_GET_CACHE_MAX) {
    const oldest = publicGetCache.keys().next().value
    if (oldest !== undefined) publicGetCache.delete(oldest)
  }
}

/** 登录/登出后清空匿名缓存，避免身份切换瞬间读到旧口径数据。 */
export function clearPublicGetCache() {
  publicGetCache.clear()
}

// 创建 axios 实例
const _axiosInstance = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL,
  timeout: 30000,
  headers: {
    'Content-Type': 'application/json',
  },
})

const request = _axiosInstance as unknown as RequestFn

// ────────────────────────────────────────────────────────────
// Token 刷新状态管理
// ────────────────────────────────────────────────────────────
const refreshes = new Map<string, Promise<string>>()
let refreshGeneration = 0

function refreshSession(refresh: string): Promise<string> {
  const pending = refreshes.get(refresh)
  if (pending) return pending
  const baseURL = import.meta.env.VITE_API_BASE_URL || ''
  const task = axios.post(`${baseURL}/api/v1/auth/refresh`, { refresh_token: refresh }, { timeout: 30000 })
    .then(({ data }) => {
      if (!data.access_token || !data.refresh_token) throw new Error('登录已过期')
      if (getRefreshToken() !== refresh) throw new Error('会话已切换')
      setTokens(data.access_token, data.refresh_token)
      refreshGeneration += 1
      return data.access_token
    })
    .finally(() => refreshes.delete(refresh))
  refreshes.set(refresh, task)
  return task
}

export function isCanceledRequest(error: { code?: string; name?: string }) {
  return axios.isCancel(error) || error?.code === 'ERR_CANCELED' || error?.name === 'CanceledError'
}

const statusMessages: Record<number, string> = {
  400: '请求参数错误',
  401: '身份验证失败，请重新登录',
  403: '权限不足，无法访问该资源',
  404: '请求的资源不存在',
  409: '操作冲突，请刷新后重试',
  422: '数据验证失败',
  429: '操作过于频繁，请稍后再试',
  500: '服务器错误，请稍后重试',
  502: '服务暂时不可用，请稍后重试',
  503: '服务暂时不可用，请稍后重试',
}

export function formatApiError(status: number, detail: unknown): string {
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (Array.isArray(detail)) {
    const issue = detail.find(item => typeof item?.msg === 'string' && item.msg.trim())
    if (issue) return `数据验证失败：${issue.msg.trim()}`
  }
  return statusMessages[status] || `请求失败 (${status})`
}

async function expireSession() {
  clearTokens()
  const { default: router } = await import('../router')
  const { pathname, search, hash } = window.location
  const redirect = pathname + search + hash
  if (!getAccessToken() && router.resolve(redirect).meta.requiresAuth) {
    await router.replace({ path: '/login', query: { redirect } })
  }
}

// 请求拦截器
_axiosInstance.interceptors.request.use(
  (config: InternalAxiosRequestConfig & { _refreshGeneration?: number; forceRefresh?: boolean }) => {
    config._refreshGeneration ??= refreshGeneration
    const token = getAccessToken()
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`
    }
    // 匿名公开 GET 命中缓存：用 adapter 短路，不发网络请求（重访瞬时复用）。
    if (!config.forceRefresh && isAnonymousGet(config)) {
      const cached = readPublicGetCache(publicGetCacheKey(config))
      if (cached !== undefined) {
        ;(config as any).__fromCache = true
        ;(config as any).adapter = () =>
          Promise.resolve({ data: cached, status: 200, statusText: 'OK', headers: {}, config })
      }
    }
    return config
  },
  (error: AxiosError) => {
    console.error('Request error:', error)
    return Promise.reject(error)
  }
)

// 响应拦截器
_axiosInstance.interceptors.response.use(
  (response: AxiosResponse) => {
    const cfg = response.config as any
    if (response.status === 200 && isAnonymousGet(cfg)) {
      writePublicGetCache(publicGetCacheKey(cfg), response.data)
    }
    return response.data
  },
  async (error: AxiosError<ApiError>) => {
    if (isCanceledRequest(error)) return Promise.reject(error)
    const originalRequest = error.config as InternalAxiosRequestConfig & {
      _retry?: boolean
      _refreshGeneration?: number
      silentNotFound?: boolean
    }
    const { response } = error
    if (response?.status === 404 && originalRequest?.silentNotFound) return Promise.reject(error)

    if (response?.status === 401 && !originalRequest?.url?.includes('/auth/login')) {
      const access = getAccessToken()
      const refresh = getRefreshToken()
      const sent = originalRequest?.headers?.Authorization
      if (
        originalRequest &&
        !originalRequest._retry &&
        sent &&
        access &&
        sent !== `Bearer ${access}` &&
        originalRequest._refreshGeneration !== undefined &&
        originalRequest._refreshGeneration < refreshGeneration
      ) {
        // 并发请求在刷新后才带着旧令牌返回 401：直接换代重试一次，不再重复刷新。
        originalRequest._retry = true
        return _axiosInstance(originalRequest)
      }
      if (sent && sent !== `Bearer ${access}`) return Promise.reject(error)
      if (refresh && originalRequest && !originalRequest._retry && !originalRequest.url?.includes('/auth/refresh')) {
        originalRequest._retry = true
        try {
          const next = await refreshSession(refresh)
          if (next !== getAccessToken()) return Promise.reject(error)
        } catch (refreshError) {
          if (getRefreshToken() === refresh) await expireSession()
          return Promise.reject(refreshError)
        }
        return _axiosInstance(originalRequest)
      }
      await expireSession()
      return Promise.reject(error)
    }

    // 网络抖动自愈：只对幂等 GET 且「没有拿到任何响应」的情况静默重试一次。
    // 生产偶发（边缘节点抖动、刷新瞬间连接被取消）时，避免首页同时弹 5 条「网络错误」。
    const cfg = (error && (error as AxiosError).config) || {}
    const method = String((cfg as any).method || 'get').toLowerCase()
    if (
      error &&
      (method === 'get' || method === 'head' || method === 'options') &&
      !(cfg as any)._networkRetried &&
      !response
    ) {
      ;(cfg as any)._networkRetried = true
      const delay = 500 + Math.round(Math.random() * 500)
      const originalData = (cfg as any).data
      return new Promise((resolve, reject) => {
        setTimeout(() => {
          _axiosInstance
            .request({ ...(cfg as any), data: originalData })
            .then(resolve)
            .catch(reject)
        }, delay)
      })
    }

    const errorMessage = response
      ? formatApiError(response.status, response.data?.detail)
      : error.request ? '网络错误，请检查网络连接' : '请求配置错误'

    if (globalErrorHandler) {
      globalErrorHandler(errorMessage, 'error')
    }

    console.error('API Error:', errorMessage, error)
    return Promise.reject(error)
  }
)

export default request
