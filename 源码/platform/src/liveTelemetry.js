export const MAX_TRACK_POINTS = 6000

/** 连接心跳不等于遥测新鲜；dataAgeMs 只由变化的飞控 server_time 推进。 */
export function isLiveStatusStale(status, dataAgeMs = null) {
  return status?.connected !== true
    || status?.status_stale === true
    || status?.cache_stale === true
    || (status?.schema === 'mango-live-flight-v1'
        && (status?.status_fresh !== true || status?.telemetry_fresh !== true))
    || status?.status_fresh === false
    || status?.telemetry_fresh === false
    || (Number.isFinite(Number(status?.status_age_s)) && Number(status.status_age_s) > 3)
    || status?.odom_fresh === false
    || (dataAgeMs !== null && dataAgeMs > 6000)
}

function finiteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value)
}

/** 只接受飞控明确标注为 home-relative Three/Y-up 的位姿。 */
export function readScenePose(status) {
  const pose = status?.scene_pose
  if (!pose || pose.frame !== 'relative_home_enu_three_yup') return null
  if (![pose.scene_x, pose.scene_y, pose.scene_z].every(finiteNumber)) return null
  return pose
}

/** 过期缓存仅供面板/轨迹回顾，不得继续驱动实时模型。 */
export function readFreshScenePose(status, stale = false) {
  return stale ? null : readScenePose(status)
}

/** 按 run_id 分桶并按 odom_seq 增量追加；旧帧/重复帧不会回写轨迹。 */
export function appendTrackPoint(track, status, maxPoints = MAX_TRACK_POINTS) {
  const pose = readScenePose(status)
  const runId = status?.run_id ? String(status.run_id) : ''
  const seq = Number(status?.odom_seq)
  if (!pose || !runId || !Number.isFinite(seq)) return track
  const previous = track && typeof track === 'object'
    ? track
    : { runId: '', lastSeq: -1, points: [] }
  if (previous.runId !== runId) {
    return {
      runId,
      lastSeq: seq,
      points: [{ x: pose.scene_x, y: pose.scene_y, z: pose.scene_z, seq }],
    }
  }
  if (seq <= previous.lastSeq) return previous
  const next = { x: pose.scene_x, y: pose.scene_y, z: pose.scene_z, seq }
  const points = previous.points.length >= maxPoints
    ? [...previous.points.slice(-maxPoints + 1), next]
    : [...previous.points, next]
  return { runId, lastSeq: seq, points }
}
