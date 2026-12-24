/** 一对令牌始终从同一处读取，避免混用不同会话。 */
export function getTokenStorage(): Storage {
  if (localStorage.getItem('auth_token')) return localStorage
  if (sessionStorage.getItem('auth_token') || sessionStorage.getItem('refresh_token')) return sessionStorage
  return localStorage
}

export function getAccessToken() {
  return getTokenStorage().getItem('auth_token')
}

export function getRefreshToken() {
  return getTokenStorage().getItem('refresh_token')
}

type TokenListener = (access: string | null, refresh: string | null) => void
const listeners = new Set<TokenListener>()

export function onTokenChange(listener: TokenListener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function removePair(storage: Storage) {
  storage.removeItem('auth_token')
  storage.removeItem('refresh_token')
}

export function setTokens(access: string, refresh: string, storage = getTokenStorage()) {
  removePair(storage === localStorage ? sessionStorage : localStorage)
  storage.setItem('auth_token', access)
  storage.setItem('refresh_token', refresh)
  listeners.forEach(listener => listener(access, refresh))
}

export function clearTokens() {
  removePair(localStorage)
  removePair(sessionStorage)
  listeners.forEach(listener => listener(null, null))
}
