export function finiteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value)
}

export function normalizeTrajectories(trajectories) {
  const list = Array.isArray(trajectories) ? trajectories : []
  return list
    .map((item, index) => {
      const points = (Array.isArray(item?.points) ? item.points : [])
        .filter(point => point && ['t', 'x', 'y', 'z'].every(key => finiteNumber(point[key])))
        .map(point => ({ ...point }))
        .sort((a, b) => a.t - b.t)
      return {
        uavId: String(item?.uav_id || `UAV-${String(index + 1).padStart(2, '0')}`),
        points,
        note: item?.note || '',
      }
    })
    .filter(item => item.points.length > 0)
}

export function trajectoryDuration(trajectories) {
  let duration = 0
  for (const trajectory of trajectories || []) {
    for (const point of trajectory.points || []) {
      if (finiteNumber(point.t) && point.t > duration) duration = point.t
    }
  }
  return duration
}

export function positionAt(points, time) {
  if (!Array.isArray(points) || points.length === 0) return null
  if (!finiteNumber(time) || time <= points[0].t) return { ...points[0] }
  const last = points[points.length - 1]
  if (time >= last.t) return { ...last }
  let low = 0
  let high = points.length - 1
  while (low + 1 < high) {
    const mid = Math.floor((low + high) / 2)
    if (points[mid].t <= time) low = mid
    else high = mid
  }
  const previous = points[low]
  const next = points[high]
  const span = next.t - previous.t
  const ratio = span > 0 ? (time - previous.t) / span : 0
  return {
    t: time,
    x: previous.x + (next.x - previous.x) * ratio,
    y: previous.y + (next.y - previous.y) * ratio,
    z: previous.z + (next.z - previous.z) * ratio,
    phase: previous.phase || next.phase,
  }
}

export function replayEvents(events) {
  return (Array.isArray(events) ? events : [])
    .filter(event => event && typeof event === 'object')
    .map((event, index) => ({
      ...event,
      event_id: String(event.event_id || `EV-${String(index + 1).padStart(4, '0')}`),
      t: finiteNumber(event.t) ? event.t : null,
    }))
    .sort((a, b) => (a.t ?? Number.POSITIVE_INFINITY) - (b.t ?? Number.POSITIVE_INFINITY))
}

export function eventPosition(event, trajectories, fallbackTime = 0) {
  if (!event) return null
  if (['x', 'y', 'z'].every(key => finiteNumber(event[key]))) {
    return { x: event.x, y: event.y, z: event.z }
  }
  const target = (trajectories || []).find(item => item.uavId === event.uav_id) || (trajectories || [])[0]
  if (!target) return null
  const time = finiteNumber(event.t) ? event.t : fallbackTime
  const position = positionAt(target.points, time)
  return position ? { x: position.x, y: position.y, z: position.z } : null
}

export function trajectoryBounds(trajectories, events = []) {
  const xs = []
  const ys = []
  const zs = []
  for (const trajectory of trajectories || []) {
    for (const point of trajectory.points || []) {
      xs.push(point.x); ys.push(point.y); zs.push(point.z)
    }
  }
  for (const event of events || []) {
    const position = eventPosition(event, trajectories, finiteNumber(event?.t) ? event.t : 0)
    if (position) { xs.push(position.x); ys.push(position.y); zs.push(position.z) }
  }
  if (!xs.length) return { minX: 0, maxX: 1, minY: 0, maxY: 1, minZ: 0, maxZ: 1, centerX: 0.5, centerY: 0.5, span: 1 }
  const minX = Math.min(...xs), maxX = Math.max(...xs)
  const minY = Math.min(...ys), maxY = Math.max(...ys)
  const minZ = Math.min(...zs), maxZ = Math.max(...zs)
  const span = Math.max(maxX - minX, maxY - minY, maxZ - minZ, 1e-6)
  return {
    minX, maxX, minY, maxY, minZ, maxZ,
    centerX: (minX + maxX) / 2,
    centerY: (minY + maxY) / 2,
    span,
  }
}

export function formatMetricValue(value, unit) {
  if (!finiteNumber(value)) return '—'
  const text = Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)))
  return unit && unit !== 'ratio' && unit !== 'bool' ? `${text} ${unit}` : text
}

export function formatBytes(value) {
  if (!finiteNumber(Number(value))) return '—'
  const bytes = Number(value)
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export function nearestEventId(events, time, tolerance = 0.05) {
  let best = null
  let bestDistance = Number.POSITIVE_INFINITY
  for (const event of events || []) {
    if (!finiteNumber(event?.t)) continue
    const distance = Math.abs(event.t - time)
    if (distance <= tolerance && distance < bestDistance) {
      best = event
      bestDistance = distance
    }
  }
  return best?.event_id || null
}
