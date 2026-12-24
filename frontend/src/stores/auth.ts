import { getAccessToken, getRefreshToken, setTokens, clearTokens, onTokenChange } from '../utils/authToken'
/**
 * 认证状态管理
 *
 * 包含用户登录状态、角色权限判断、Token 自动刷新等功能。
 */
import { defineStore } from 'pinia'
import { ref, computed, onScopeDispose } from 'vue'
import type { LoginResponse, User, UserRole } from '../types/user'
import * as authApi from '../api/auth'
import { clearPublicGetCache } from '../api/index'

export const useAuthStore = defineStore('auth', () => {
  // 状态
  const user = ref<User | null>(null)
  const token = ref<string | null>(null)
  const refreshTokenValue = ref<string | null>(null)

  onScopeDispose(onTokenChange((access, refresh) => {
    token.value = access
    refreshTokenValue.value = refresh
    if (!access) user.value = null
    clearPublicGetCache()
  }))

  // 计算属性
  const isAuthenticated = computed(() => !!token.value)

  /**
   * 是否为超级管理员
   */
  const isAdmin = computed(() => user.value?.role === 'admin')

  /**
   * 是否为审核员（包含管理员）
   * 用于内容审核相关能力，不代表拥有系统管理权限。
   */
  const isAuditor = computed(() =>
    user.value?.role === 'admin' || user.value?.role === 'auditor'
  )

  const isTagger = computed(() =>
    user.value?.role === 'admin' || user.value?.role === 'auditor' || user.value?.role === 'tagger'
  )

  /**
   * 是否有审核权限（管理员或审核员）
   */
  const canReview = computed(() => isAuditor.value)

  /**
   * 检查用户是否拥有指定角色
   */
  function hasRole(role: UserRole | UserRole[]): boolean {
    if (!user.value) return false
    if (Array.isArray(role)) {
      return role.includes(user.value.role)
    }
    return user.value.role === role
  }

  /**
   * 初始化只执行一次（App.vue 与路由守卫都会调用），返回同一个 Promise，
   * 让守卫可以 await 到「用户信息已回填」之后再判断角色权限。
   */
  let initPromise: Promise<void> | null = null

  async function restoreSession(): Promise<void> {
    token.value = getAccessToken()
    refreshTokenValue.value = getRefreshToken()
    if (!token.value) return
    // 401 由拦截器统一处理，网络故障不重复刷新。
    await fetchCurrentUser().catch(() => undefined)
  }

  // 从 localStorage / sessionStorage 初始化（幂等）
  function initFromStorage(): Promise<void> {
    if (!initPromise) initPromise = restoreSession()
    return initPromise
  }

  /**
   * 等待本地会话恢复完成；未初始化时主动触发。路由守卫在判断角色权限前必须 await。
   */
  function whenReady(): Promise<void> {
    return initFromStorage()
  }

  /**
   * 写入会话：remember=true 存 localStorage（长期），false 存 sessionStorage（关标签页即失效）。
   * 两处互斥，避免旧 token 残留导致「记住我」失效。
   */
  function persistSession(response: LoginResponse, remember = true) {
    setTokens(response.access_token, response.refresh_token, remember ? localStorage : sessionStorage)
    user.value = response.user
  }

  // 用户登录（支持学号 / 邮箱 / 用户名）
  async function login(identifier: string, password: string, remember = true) {
    const response = await authApi.login({ identifier, password })
    persistSession(response, remember)
    return response
  }

  /**
   * 邮箱验证码登录（免密码）。
   */
  async function loginWithCode(email: string, code: string, remember = true) {
    const response = await authApi.loginWithCode({ email, code })
    persistSession(response, remember)
    return response
  }

  // 用户登出
  function logout() {
    clearTokens()
  }

  // 获取当前用户信息
  async function fetchCurrentUser() {
    const userData = await authApi.getCurrentUser()
    if (token.value) user.value = userData
    return userData
  }

  /**
   * 使用 Refresh Token 刷新 Access Token
   *
   * 刷新成功后更新原存储位置和内存中的 Token。
   */
  async function refreshAccessToken() {
    if (!refreshTokenValue.value) {
      throw new Error('No refresh token available')
    }

    const refresh = refreshTokenValue.value
    const response = await authApi.refreshToken(refresh)
    if (getRefreshToken() !== refresh) throw new Error('会话已切换')
    setTokens(response.access_token, response.refresh_token)

    // 刷新后重新获取用户信息
    await fetchCurrentUser()

    return response
  }

  return {
    user,
    token,
    refreshTokenValue,
    isAuthenticated,
    isAdmin,
    isAuditor,
    isTagger,
    canReview,
    hasRole,
    initFromStorage,
    whenReady,
    login,
    loginWithCode,
    logout,
    fetchCurrentUser,
    refreshAccessToken,
  }
})
