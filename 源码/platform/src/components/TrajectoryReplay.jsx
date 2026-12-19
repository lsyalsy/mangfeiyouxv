import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Box, Clock3, Map as MapIcon, Pause, Play, RotateCcw, Route as RouteIcon, TriangleAlert,
} from 'lucide-react'
import { EmptyState, Select, StatusBadge } from './UI.jsx'
import {
  eventPosition, finiteNumber, nearestEventId,
  normalizeTrajectories, positionAt, replayEvents, trajectoryBounds, trajectoryDuration,
} from '../experimentReplay.js'

const UAV_COLORS = ['#326b50', '#47758e', '#b77a36', '#8a5a9b', '#3f8f8a', '#b85449']

function formatTime(value) {
  return finiteNumber(value) ? Number(value).toFixed(1) : '0.0'
}

function TrajectoryMap2D({ trajectories, events, time, bounds }) {
  const width = 100
  const height = 68
  const padding = 6
  const spanX = Math.max(bounds.maxX - bounds.minX, 1e-6)
  const spanY = Math.max(bounds.maxY - bounds.minY, 1e-6)
  const scale = Math.min((width - padding * 2) / spanX, (height - padding * 2) / spanY)
  const offsetX = (width - spanX * scale) / 2
  const offsetY = (height - spanY * scale) / 2
  const project = (x, y) => [
    offsetX + (x - bounds.minX) * scale,
    height - (offsetY + (y - bounds.minY) * scale),
  ]
  return <svg className="trajectory-map-2d" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="实验轨迹二维地图回放">
    <defs>
      <pattern id="trajectory-grid" width="8" height="8" patternUnits="userSpaceOnUse">
        <path d="M 8 0 L 0 0 0 8" fill="none" stroke="#e2ebe2" strokeWidth="0.25" />
      </pattern>
    </defs>
    <rect x="0" y="0" width={width} height={height} rx="2" fill="#f5f9f4" />
    <rect x="0" y="0" width={width} height={height} rx="2" fill="url(#trajectory-grid)" />
    {events.filter(event => finiteNumber(event.t)).map(event => {
      const position = eventPosition(event, trajectories, time)
      if (!position) return null
      const [cx, cy] = project(position.x, position.y)
      const active = nearestEventId(events, time) === event.event_id
      return <circle key={event.event_id} cx={cx} cy={cy} r={active ? 1.9 : 1.2}
        fill={active ? '#b85449' : '#d99545'} stroke="#fff" strokeWidth="0.4">
        <title>{`${event.event_id} · ${event.type}${event.message ? ' · ' + event.message : ''}`}</title>
      </circle>
    })}
    {trajectories.map((trajectory, index) => {
      const color = UAV_COLORS[index % UAV_COLORS.length]
      const points = trajectory.points.map(point => project(point.x, point.y).join(',')).join(' ')
      const current = positionAt(trajectory.points, time)
      const [cx, cy] = current ? project(current.x, current.y) : [0, 0]
      return <g key={trajectory.uavId}>
        <polyline points={points} fill="none" stroke={color} strokeWidth="0.9" strokeLinejoin="round" strokeLinecap="round" opacity="0.85" />
        <circle cx={cx} cy={cy} r="1.7" fill={color} stroke="#fff" strokeWidth="0.5" />
      </g>
    })}
  </svg>
}

function TrajectoryScene3D({ trajectories, events, timeRef, onFallback }) {
  const mountRef = useRef(null)

  useEffect(() => {
    let disposed = false
    let cleanup = () => {}
    const bounds = trajectoryBounds(trajectories, events)
    const worldSpan = 24
    const scale = worldSpan / bounds.span
    const mapPoint = (x, y, z) => [
      (x - bounds.centerX) * scale,
      (z - bounds.minZ) * scale + 0.35,
      -(y - bounds.centerY) * scale,
    ]

    Promise.all([
      import('three'),
      import('three/examples/jsm/controls/OrbitControls.js'),
    ]).then(([THREE, { OrbitControls }]) => {
      if (disposed || !mountRef.current) return
      const container = mountRef.current
      const scene = new THREE.Scene()
      scene.background = new THREE.Color('#f5f9f4')
      const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 500)
      camera.position.set(worldSpan * 0.85, worldSpan * 0.8, worldSpan * 0.85)
      const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false })
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
      renderer.setSize(container.clientWidth || 640, container.clientHeight || 340, false)
      container.appendChild(renderer.domElement)
      const controls = new OrbitControls(camera, renderer.domElement)
      controls.target.set(0, 1.2, 0)
      controls.enableDamping = true
      controls.dampingFactor = 0.08
      controls.maxPolarAngle = Math.PI * 0.49
      controls.minDistance = 8
      controls.maxDistance = 80
      controls.update()
      scene.add(new THREE.HemisphereLight(0xffffff, 0x8a9a8d, 2.1))
      const sun = new THREE.DirectionalLight(0xfff5df, 2.4)
      sun.position.set(-18, 30, 16)
      scene.add(sun)

      const gridSize = Math.max(worldSpan * 1.25, 12)
      const grid = new THREE.GridHelper(gridSize, 16, 0xb8cbbd, 0xdfe8e0)
      grid.position.y = 0
      scene.add(grid)
      const axes = new THREE.AxesHelper(3)
      axes.position.set(-gridSize / 2, 0.02, gridSize / 2)
      scene.add(axes)

      const disposable = []
      const uavEntries = []
      trajectories.forEach((trajectory, index) => {
        const color = UAV_COLORS[index % UAV_COLORS.length]
        const points = trajectory.points.map(point => {
          const [x, y, z] = mapPoint(point.x, point.y, point.z)
          return new THREE.Vector3(x, y, z)
        })
        if (points.length > 1) {
          const geometry = new THREE.BufferGeometry().setFromPoints(points)
          const material = new THREE.LineBasicMaterial({ color })
          const line = new THREE.Line(geometry, material)
          scene.add(line)
          disposable.push(geometry, material)
        }
        const markerGeometry = new THREE.SphereGeometry(0.42, 18, 18)
        const markerMaterial = new THREE.MeshStandardMaterial({
          color, emissive: color, emissiveIntensity: 0.35, roughness: 0.4,
        })
        const marker = new THREE.Mesh(markerGeometry, markerMaterial)
        scene.add(marker)
        disposable.push(markerGeometry, markerMaterial)
        uavEntries.push({ trajectory, marker })
      })

      const eventEntries = []
      events.forEach(event => {
        if (!finiteNumber(event.t)) return
        const position = eventPosition(event, trajectories, event.t)
        if (!position) return
        const [x, y, z] = mapPoint(position.x, position.y, position.z)
        const geometry = new THREE.ConeGeometry(0.32, 0.9, 8)
        const material = new THREE.MeshStandardMaterial({
          color: '#d99545', emissive: '#b77a36', emissiveIntensity: 0.25,
        })
        const marker = new THREE.Mesh(geometry, material)
        marker.position.set(x, y + 0.85, z)
        scene.add(marker)
        disposable.push(geometry, material)
        eventEntries.push({ event, marker, material })
      })

      const resize = () => {
        const width = container.clientWidth || 640
        const height = container.clientHeight || 340
        renderer.setSize(width, height, false)
        camera.aspect = width / height
        camera.updateProjectionMatrix()
      }
      const observer = new ResizeObserver(resize)
      observer.observe(container)
      resize()

      const duration = trajectoryDuration(trajectories)
      const tolerance = Math.max(duration * 0.012, 0.12)
      let frame
      const animate = () => {
        if (disposed) return
        frame = requestAnimationFrame(animate)
        const currentTime = timeRef.current
        uavEntries.forEach(({ trajectory, marker }) => {
          const position = positionAt(trajectory.points, currentTime)
          if (position) {
            const [x, y, z] = mapPoint(position.x, position.y, position.z)
            marker.position.set(x, y + 0.25, z)
          }
        })
        eventEntries.forEach(({ event, marker, material }) => {
          const active = Math.abs(event.t - currentTime) <= tolerance
          marker.scale.setScalar(active ? 1.65 : 1)
          material.color.set(active ? '#b85449' : '#d99545')
          material.emissive.set(active ? '#8f3a31' : '#b77a36')
        })
        controls.update()
        renderer.render(scene, camera)
      }
      animate()

      cleanup = () => {
        disposed = true
        cancelAnimationFrame(frame)
        observer.disconnect()
        controls.dispose()
        renderer.dispose()
        disposable.forEach(item => item.dispose?.())
        renderer.domElement.remove()
      }
    }).catch(() => {
      if (!disposed) onFallback()
    })

    return () => {
      disposed = true
      cleanup()
    }
  }, [trajectories, events, timeRef, onFallback])

  return <div className="trajectory-three" ref={mountRef} data-testid="trajectory-three" />
}

export default function TrajectoryReplay({
  trajectories = [], coordinateFrame = '', unit = '', note = '', events = [],
}) {
  const normalized = useMemo(() => normalizeTrajectories(trajectories), [trajectories])
  const normalizedEvents = useMemo(() => replayEvents(events), [events])
  const duration = useMemo(() => trajectoryDuration(normalized), [normalized])
  const bounds = useMemo(
    () => trajectoryBounds(normalized, normalizedEvents),
    [normalized, normalizedEvents],
  )
  const [time, setTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [viewMode, setViewMode] = useState('3d')
  const [webglFailed, setWebglFailed] = useState(false)
  const timeRef = useRef(0)
  timeRef.current = time
  const handleFallback = useCallback(() => setWebglFailed(true), [])

  useEffect(() => {
    setTime(0)
    setPlaying(false)
  }, [trajectories])

  useEffect(() => {
    if (!playing) return undefined
    if (duration <= 0) {
      setPlaying(false)
      return undefined
    }
    let frame
    let last = performance.now()
    const tick = now => {
      const delta = Math.min((now - last) / 1000, 0.25)
      last = now
      setTime(previous => Math.min(duration, previous + delta * speed))
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [playing, speed, duration])

  useEffect(() => {
    if (playing && duration > 0 && time >= duration) setPlaying(false)
  }, [playing, time, duration])

  const hasTrajectory = normalized.length > 0
  const totalPoints = normalized.reduce((sum, item) => sum + item.points.length, 0)
  const activeEventId = nearestEventId(normalizedEvents, time)
  const togglePlay = () => {
    if (duration <= 0) return
    if (time >= duration) setTime(0)
    setPlaying(value => !value)
  }
  const seek = value => {
    const next = Number(value)
    if (!Number.isFinite(next)) return
    setPlaying(false)
    setTime(Math.max(0, Math.min(duration || 0, next)))
  }
  const use2d = viewMode === '2d' || webglFailed
  const sliderMax = duration > 0 ? duration : 1

  return <div className="trajectory-replay" data-testid="trajectory-replay">
    <div className="trajectory-stage">
      {!hasTrajectory ? (
        <EmptyState
          icon={RouteIcon}
          title="该实验没有轨迹数据"
          description={note || 'trajectories.json 中 trajectories 为空；非轨迹任务需按格式注明原因，不绘制假轨迹。'}
        />
      ) : use2d ? (
        <TrajectoryMap2D trajectories={normalized} events={normalizedEvents} time={time} bounds={bounds} />
      ) : (
        <TrajectoryScene3D
          trajectories={normalized}
          events={normalizedEvents}
          timeRef={timeRef}
          onFallback={handleFallback}
        />
      )}
      {hasTrajectory && <div className="trajectory-stage-overlay">
        <span className="scene-label"><i />{use2d ? '二维地图回放' : '三维轨迹回放'}</span>
        <span className="scene-sublabel">
          {coordinateFrame || '未声明坐标系'} · {unit || 'm'}
          {webglFailed ? ' · WebGL 不可用，已降级二维' : ''}
        </span>
        {normalized.length > 1 && <div className="trajectory-legend">
          {normalized.map((item, index) => <span key={item.uavId}>
            <i style={{ background: UAV_COLORS[index % UAV_COLORS.length] }} />{item.uavId}
          </span>)}
        </div>}
      </div>}
    </div>

    {hasTrajectory && <>
      <div className="trajectory-controls">
        <button className="replay-play" type="button" onClick={togglePlay} disabled={duration <= 0}
          aria-label={playing ? '暂停回放' : '播放回放'}>
          {playing ? <Pause size={18} /> : <Play size={18} />}
        </button>
        <button className="icon-button" type="button" onClick={() => { setPlaying(false); setTime(0) }}
          title="回到起点" aria-label="回到起点"><RotateCcw size={16} /></button>
        <span className="replay-time" data-testid="replay-time">
          {formatTime(time)} / {formatTime(duration)} s
        </span>
        <input
          className="replay-range"
          type="range"
          min="0"
          max={sliderMax}
          step={sliderMax / 500}
          value={Math.min(time, sliderMax)}
          onChange={event => seek(event.target.value)}
          aria-label="回放时间轴"
          disabled={duration <= 0}
        />
        <Select value={speed} onChange={event => setSpeed(Number(event.target.value))}
          aria-label="回放速度" className="speed-select">
          <option value="0.5">0.5×</option>
          <option value="1">1×</option>
          <option value="2">2×</option>
          <option value="4">4×</option>
        </Select>
        <div className="trajectory-view-switch">
          <button type="button" className={!use2d ? 'active' : ''} onClick={() => setViewMode('3d')}
            disabled={webglFailed}><Box size={13} />三维</button>
          <button type="button" className={use2d ? 'active' : ''} onClick={() => setViewMode('2d')}>
            <MapIcon size={13} />二维
          </button>
        </div>
        <StatusBadge tone={playing ? 'blue' : 'neutral'}>
          {duration <= 0 ? '单点轨迹' : playing ? '回放中' : time >= duration ? '已完成' : '已暂停'}
        </StatusBadge>
      </div>

      <div className="replay-timeline-wrap">
        <div className="replay-event-track" aria-label="时间轴事件标记">
          {normalizedEvents.filter(event => finiteNumber(event.t)).map(event => {
            const ratio = duration > 0 ? Math.max(0, Math.min(1, event.t / duration)) : 0
            const active = activeEventId === event.event_id
            return <button
              key={event.event_id}
              type="button"
              className={`replay-event-marker ${active ? 'active' : ''}`}
              style={{ left: `${ratio * 100}%` }}
              title={`${formatTime(event.t)} s · ${event.type}${event.message ? ' · ' + event.message : ''}`}
              aria-label={`跳转到事件 ${event.type}（${formatTime(event.t)} 秒）`}
              onClick={() => seek(event.t)}
            />
          })}
        </div>
        <div className="trajectory-meta">
          <span><Clock3 size={13} />时长 {formatTime(duration)} s</span>
          <span>{normalized.length} 架无人机 · {totalPoints} 个轨迹点 · {normalizedEvents.length} 个事件</span>
          {note && <span>{note}</span>}
        </div>
      </div>
    </>}

    {!hasTrajectory && note && <p className="trajectory-note"><TriangleAlert size={13} />{note}</p>}

    <div className="trajectory-events" data-testid="trajectory-events">
      <header>
        <strong>事件标记</strong>
        <span>{normalizedEvents.length} 条</span>
      </header>
      {normalizedEvents.length ? <div className="trajectory-event-list">
        {normalizedEvents.map(event => {
          const active = activeEventId === event.event_id
          return <button
            key={event.event_id}
            type="button"
            className={`trajectory-event ${active ? 'active' : ''}`}
            onClick={() => seek(finiteNumber(event.t) ? event.t : 0)}
          >
            <span className="event-time">{finiteNumber(event.t) ? `${formatTime(event.t)} s` : '—'}</span>
            <div>
              <strong>{event.type}</strong>
              {event.message && <small>{event.message}</small>}
              <em>{event.event_id}{event.uav_id ? ` · ${event.uav_id}` : ''}{event.severity ? ` · 级别 ${event.severity}` : ''}</em>
            </div>
          </button>
        })}
      </div> : <p className="live-hint">events.json 中没有事件记录。</p>}
    </div>
  </div>
}
