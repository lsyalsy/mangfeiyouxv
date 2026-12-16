import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './store.jsx'
import { appendTrackPoint, isLiveStatusStale } from './liveTelemetry.js'

export { appendTrackPoint, readScenePose, MAX_TRACK_POINTS, isLiveStatusStale } from './liveTelemetry.js'

export function useOrchardMission(missionId = null) {
  const [missionData, setMissionData] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setError('')
    const query = missionId ? `?mission_id=${encodeURIComponent(missionId)}` : ''
    api(`/api/live/orchard-mission${query}`)
      .then(result => { if (active) setMissionData(result) })
      .catch(err => { if (active) setError(err.message || '果园任务读取失败') })
    return () => { active = false }
  }, [missionId])
  return { missionData, error }
}

export function useFleetStatus(refreshMs = 4000) {
  const [fleet, setFleet] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let disposed = false
    let timer = null
    const load = async () => {
      try {
        const next = await api('/api/live/fleet')
        if (!disposed) { setFleet(next); setError('') }
      } catch (err) {
        if (!disposed) setError(err.message || '机队状态读取失败')
      } finally {
        if (!disposed) timer = setTimeout(load, refreshMs)
      }
    }
    load()
    return () => { disposed = true; if (timer) clearTimeout(timer) }
  }, [refreshMs])
  return { fleet, error }
}

/**
 * SSE 是主通道；HTTP /status 仅在 SSE 断开时兜底。EventSource 自动重连，
 * Cookie 由浏览器同源发送，前端不接触控制 token。
 */
export function useLiveFlightStream() {
  const [status, setStatus] = useState(null)
  const [streamOnline, setStreamOnline] = useState(false)
  const [lastEventAt, setLastEventAt] = useState(0)
  const [lastDataAt, setLastDataAt] = useState(0)
  const [now, setNow] = useState(Date.now())
  const [track, setTrack] = useState({ runId: '', lastSeq: -1, points: [] })
  const streamOnlineRef = useRef(false)
  const lastServerTimeRef = useRef(null)

  const acceptStatus = useCallback(next => {
    if (!next || typeof next !== 'object') return
    const receivedAt = Date.now()
    setStatus(next)
    setLastEventAt(receivedAt)
    // 心跳只证明 SSE 连接活着；只有新的网关 server_time 才证明遥测仍在更新。
    const dataTime = Number(next.server_time)
    if (Number.isFinite(dataTime) && dataTime !== lastServerTimeRef.current) {
      lastServerTimeRef.current = dataTime
      if (next.connected === true) setLastDataAt(receivedAt)
    }
    setTrack(previous => appendTrackPoint(previous, next))
  }, [])

  const refresh = useCallback(async () => {
    try {
      const next = await api('/api/live/status')
      acceptStatus(next)
      return next
    } catch {
      return null
    }
  }, [acceptStatus])

  useEffect(() => {
    let disposed = false
    const source = new EventSource('/api/live/stream')
    source.addEventListener('open', () => {
      if (disposed) return
      streamOnlineRef.current = true
      setStreamOnline(true)
    })
    source.addEventListener('status', event => {
      if (disposed) return
      try { acceptStatus(JSON.parse(event.data)) } catch { /* 忽略半条/异常事件，等待下一帧 */ }
    })
    source.addEventListener('error', () => {
      if (disposed) return
      streamOnlineRef.current = false
      setStreamOnline(false)
    })
    refresh()
    const fallback = setInterval(() => {
      if (!document.hidden && !streamOnlineRef.current) refresh()
    }, 2500)
    const clock = setInterval(() => setNow(Date.now()), 1000)
    return () => {
      disposed = true
      source.close()
      clearInterval(fallback)
      clearInterval(clock)
    }
  }, [acceptStatus, refresh])

  const ageMs = lastEventAt ? Math.max(0, now - lastEventAt) : null
  const dataAgeMs = lastDataAt ? Math.max(0, now - lastDataAt) : null
  const stale = isLiveStatusStale(status, dataAgeMs)

  return {
    status,
    streamOnline,
    lastEventAt,
    eventAgeS: ageMs === null ? null : ageMs / 1000,
    stale,
    track,
    refresh,
  }
}
