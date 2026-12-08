/**
 * Axios 请求封装
 *
 * 包含 Token 自动刷新、全局错误处理等功能。
 *
 * 注意：响应拦截器返回 response.data（已解包），
 * 因此 request.get<T>() 实际返回 Promise<T>，而非 Promise<AxiosResponse<T>>。
 */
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
  const hasToken = !!(localStorage.getItem('auth_token') || sessionStorage.getItem('auth_token'))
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
let isRefreshing = false
let failedQueue: { resolve: (value: any) => void; reject: (error: any) => void }[] = []

function processQueue(error: any, token: string | null = null) {
  failedQueue.forEach((prom) => {
    if (error) {
      prom.reject(error)
    } else {
      prom.resolve(token)
    }
  })
  failedQueue = []
}

// 请求拦截器
_axiosInstance.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    const token = localStorage.getItem('auth_token') || sessionStorage.getItem('auth_token')
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`
    }
    // 匿名公开 GET 命中缓存：用 adapter 短路，不发网络请求（重访瞬时复用）。
    if (isAnonymousGet(config)) {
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
    const originalRequest = error.config as InternalAxiosRequestConfig & { _retry?: boolean }
    const { response } = error

    if (
      response?.status === 401 &&
      !originalRequest._retry &&
      !originalRequest.url?.includes('/auth/refresh') &&
      !originalRequest.url?.includes('/auth/login')
    ) {
      const refreshTokenStr = localStorage.getItem('refresh_token') || sessionStorage.getItem('refresh_token')

      if (refreshTokenStr) {
        if (isRefreshing) {
          return new Promise((resolve, reject) => {
            failedQueue.push({ resolve, reject })
          }).then((newToken) => {
            originalRequest.headers.Authorization = `Bearer ${newToken}`
            return _axiosInstance(originalRequest)
          })
        }

        originalRequest._retry = true
        isRefreshing = true

        try {
          const baseURL = import.meta.env.VITE_API_BASE_URL || ''
          const res = await axios.post(`${baseURL}/api/v1/auth/refresh`, {
            refresh_token: refreshTokenStr,
          })

          const { access_token, refresh_token } = res.data
          // 保持与原存储位置一致
          if (localStorage.getItem('auth_token')) {
            localStorage.setItem('auth_token', access_token)
            localStorage.setItem('refresh_token', refresh_token)
          } else {
            sessionStorage.setItem('auth_token', access_token)
            sessionStorage.setItem('refresh_token', refresh_token)
          }

          processQueue(null, access_token)

          originalRequest.headers.Authorization = `Bearer ${access_token}`
          return _axiosInstance(originalRequest)
        } catch (refreshError) {
          processQueue(refreshError, null)
          localStorage.removeItem('auth_token')
          localStorage.removeItem('refresh_token')
          sessionStorage.removeItem('auth_token')
          sessionStorage.removeItem('refresh_token')
          if (window.location.pathname !== '/login') {
            window.location.href = '/login'
          }
          return Promise.reject(refreshError)
        } finally {
          isRefreshing = false
        }
      }
    }

    // 网络抖动自愈：只对幂等 GET 且「没有拿到任何响应」的情况静默重试一次。
    // 生产偶发（边缘节点抖动、刷新瞬间连接被取消）时，避免首页同时弹 5 条「网络错误」。
    const cfg = (error && (error as AxiosError).config) || {}
    const method = String((cfg as any).method || 'get').toLowerCase()
    const isCanceled = !!(error && ((error as any).code === 'ERR_CANCELED' || (error as any).__CANCEL__))
    if (
      error &&
      (method === 'get' || method === 'head' || method === 'options') &&
      !isCanceled &&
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

    let errorMessage = '请求失败'

    if (response) {
      switch (response.status) {
        case 400:
          errorMessage = response.data?.detail || '请求参数错误'
          break
        case 401:
          errorMessage = '身份验证失败，请重新登录'
          localStorage.removeItem('auth_token')
          localStorage.removeItem('refresh_token')
          sessionStorage.removeItem('auth_token')
          sessionStorage.removeItem('refresh_token')
          if (window.location.pathname !== '/login') {
            setTimeout(() => {
              window.location.href = '/login'
            }, 1000)
          }
          break
        case 403:
          errorMessage = '权限不足，无法访问该资源'
          break
        case 404:
          errorMessage = '请求的资源不存在'
          break
        case 422:
          errorMessage = response.data?.detail || '数据验证失败'
          break
        case 429:
          errorMessage = '操作过于频繁，请稍后再试'
          break
        case 500:
          errorMessage = '服务器错误，请稍后重试'
          break
        case 502:
        case 503:
          errorMessage = '服务暂时不可用，请稍后重试'
          break
        default:
          errorMessage = response.data?.detail || `请求失败 (${response.status})`
      }
    } else if (error.request) {
      errorMessage = '网络错误，请检查网络连接'
    } else {
      errorMessage = '请求配置错误'
    }

    if (globalErrorHandler) {
      globalErrorHandler(errorMessage, 'error')
    }

    console.error('API Error:', errorMessage, error)
    return Promise.reject(error)
  }
)

export default request
