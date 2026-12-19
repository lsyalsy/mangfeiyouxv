import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import {
  isValidRuntimeMode, modeMeta, persistRuntimeMode, readInitialRuntimeMode,
} from './runtimeMode.js'

const AppContext = createContext(null)

let csrfToken = ''
let unauthorizedHandler = null

export function setCsrfToken(token) {
  csrfToken = token || ''
}

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler
}

function csrfCookie() {
  const item = document.cookie.split('; ').find(part => part.startsWith('mango_csrf='))
  if (!item) return ''
  try { return decodeURIComponent(item.slice('mango_csrf='.length)) }
  catch { return '' }
}

export async function api(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase()
  const isWrite = ['POST', 'PATCH', 'PUT', 'DELETE'].includes(method)
  const csrfExempt = path === '/api/auth/login' || path.startsWith('/api/ingest/')
  const body = options.body && typeof options.body !== 'string' && !(options.body instanceof FormData)
    ? JSON.stringify(options.body)
    : options.body
  const headers = { Accept: 'application/json', ...(body !== undefined && !(body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}), ...(options.headers || {}) }
  if (isWrite && !csrfExempt) {
    const token = csrfToken || csrfCookie()
    if (token) headers['X-CSRF-Token'] = token
  }
  const response = await fetch(path, {
    ...options,
    method,
    headers,
    body,
    credentials: 'same-origin',
  })
  const contentType = response.headers.get('content-type') || ''
  const payload = contentType.includes('application/json') ? await response.json() : await response.text()
  if (payload?.csrf_token) setCsrfToken(payload.csrf_token)
  if (!response.ok) {
    const message = typeof payload?.error === 'string'
      ? payload.error
      : payload?.error?.message || payload?.message || `请求失败（${response.status}）`
    const error = new Error(message)
    error.status = response.status
    error.payload = payload
    if (response.status === 401 && path !== '/api/auth/me' && path !== '/api/auth/login' && !path.startsWith('/api/ingest/')) {
      setCsrfToken('')
      unauthorizedHandler?.(error)
    }
    throw error
  }
  return payload
}

export function downloadJson(filename, value) {
  const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function downloadCsv(filename, rows) {
  if (!rows?.length) return
  const headers = Object.keys(rows[0])
  const escape = value => `"${String(value ?? '').replaceAll('"', '""')}"`
  const text = '﻿' + [headers, ...rows.map(row => headers.map(key => escape(row[key])))].map(row => row.join(',')).join('\r\n')
  const blob = new Blob([text], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const categoryLabels = {
  PEST: '虫害', DISEASE: '病害', GROWTH: '长势异常', FOREIGN: '异物', FIRE: '火点',
}
export const actionLabels = {
  SPRAY_UP: '增量喷施', STOP: '停喷', RECHECK: '人工复检', SPRAY: '常规喷施',
}
export const truthLabels = { REAL: '真实事件', DECOY: '诱饵/干扰' }
export const disposalLabels = { CONFIRMED: '确证', SUSPECTED: '疑似', UNKNOWN: '未知 OOD' }
export const deviceTypeLabels = { drone: '无人机', sensor: '环境传感器', edge: '边缘计算', gateway: '接入网关' }
export const missionTypeLabels = { 巡检: '巡检', 飞防: '飞防', 运输: '运输', 基础飞行验证: '基础验证' }

export function formatNumber(value, digits = 0) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: digits, minimumFractionDigits: 0 }).format(value)
}

export function formatDate(value, withTime = true) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit', day: '2-digit', ...(withTime ? { hour: '2-digit', minute: '2-digit' } : {}), hour12: false,
  }).format(date)
}

export const roleLabels = { VIEWER: '只读查看者', EDITOR: '编辑成员', ADMIN: '管理员' }

export function AppProvider({ children }) {
  const [user, setUser] = useState(null)
  const [authReady, setAuthReady] = useState(false)
  const [authError, setAuthError] = useState('')
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [toasts, setToasts] = useState([])
  const [health, setHealth] = useState(false)
  const [runtimeMode, setRuntimeModeState] = useState(() => readInitialRuntimeMode(window.location.search))
  const [runtimeModes, setRuntimeModes] = useState(null)

  const setRuntimeMode = useCallback(mode => {
    if (!isValidRuntimeMode(mode)) return
    persistRuntimeMode(mode)
    setRuntimeModeState(mode)
  }, [])

  const toast = useCallback((message, tone = 'success') => {
    const id = crypto.randomUUID()
    setToasts(items => [...items, { id, message, tone }])
    setTimeout(() => setToasts(items => items.filter(item => item.id !== id)), 4200)
  }, [])

  const clearSession = useCallback(() => {
    setUser(null)
    setData(null)
    setError('')
    setCsrfToken('')
  }, [])

  const applySession = useCallback(payload => {
    setUser(payload?.user || null)
    setCsrfToken(payload?.csrf_token || '')
  }, [])

  const checkSession = useCallback(async () => {
    setAuthError('')
    try {
      const payload = await api('/api/auth/me')
      applySession(payload)
      return payload?.user || null
    } catch (err) {
      setUser(null)
      setAuthError(err.message)
      return null
    } finally {
      setAuthReady(true)
    }
  }, [applySession])

  const login = useCallback(async (username, password) => {
    setAuthError('')
    const payload = await api('/api/auth/login', { method: 'POST', body: { username, password } })
    applySession(payload)
    return payload.user
  }, [applySession])

  const logout = useCallback(async () => {
    try { await api('/api/auth/logout', { method: 'POST' }) }
    finally { clearSession() }
  }, [clearSession])

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSession()
      toast('登录状态已失效，请重新登录', 'warning')
    })
    return () => setUnauthorizedHandler(null)
  }, [clearSession, toast])

  const refresh = useCallback(async () => {
    try {
      const payload = await api('/api/bootstrap')
      setData(payload)
      if (payload.runtime_modes) {
        setRuntimeModes(payload.runtime_modes)
        setRuntimeModeState(previous => (
          previous || (isValidRuntimeMode(payload.runtime_modes.default_mode)
            ? payload.runtime_modes.default_mode : 'offline_experiment')
        ))
      }
      // bootstrap 会随轮询反复执行；相同用户对象必须保持引用稳定，
      // 否则依赖 user 的加载 effect 会形成无限刷新。
      if (payload.current_user) {
        const nextUser = payload.current_user
        setUser(previous => {
          if (!previous) return nextUser
          const changed = Object.keys(nextUser).some(key => previous[key] !== nextUser[key])
          return changed ? { ...previous, ...nextUser } : previous
        })
      }
      setError('')
      setHealth(true)
      return payload
    } catch (err) {
      setError(err.message)
      setHealth(false)
      throw err
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { checkSession() }, [checkSession])

  useEffect(() => {
    if (!user) {
      setLoading(false)
      return undefined
    }
    setLoading(true)
    refresh().catch(() => {})
    const timer = setInterval(async () => {
      try {
        await api('/api/health')
        setHealth(true)
        const modePayload = await api('/api/runtime-mode')
        if (modePayload?.modes) setRuntimeModes(modePayload)
      } catch {
        setHealth(false)
      }
    }, 15000)
    return () => clearInterval(timer)
  }, [user, refresh])

  const canWrite = ['EDITOR', 'ADMIN'].includes(user?.role)
  const isAdmin = user?.role === 'ADMIN'
  const effectiveRuntimeMode = runtimeMode
    || (isValidRuntimeMode(runtimeModes?.default_mode) ? runtimeModes.default_mode : 'offline_experiment')
  const activeModeInfo = useMemo(() => {
    const list = runtimeModes?.modes || []
    return list.find(item => item.id === effectiveRuntimeMode) || null
  }, [runtimeModes, effectiveRuntimeMode])
  const value = useMemo(() => ({
    data, loading, error, refresh, toast, health,
    user, authReady, authError, checkSession, login, logout, setUser,
    canWrite, isAdmin,
    runtimeMode: effectiveRuntimeMode, runtimeModes, activeModeInfo,
    setRuntimeMode, modeMeta,
  }), [data, loading, error, refresh, toast, health, user, authReady, authError, checkSession, login, logout, canWrite, isAdmin, effectiveRuntimeMode, runtimeModes, activeModeInfo, setRuntimeMode])
  return <AppContext.Provider value={value}>
    {children}
    <div className="toast-region" aria-live="polite">
      {toasts.map(item => <div className={`toast toast-${item.tone}`} key={item.id}>
        <span className="toast-dot" />{item.message}
      </div>)}
    </div>
  </AppContext.Provider>
}

export function useApp() {
  const context = useContext(AppContext)
  if (!context) throw new Error('useApp must be used within AppProvider')
  return context
}
