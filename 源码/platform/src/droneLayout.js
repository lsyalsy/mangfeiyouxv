export const DEFAULT_HOME = Object.freeze({
  x: 14.960386,
  y: -15.149575,
  z: 0.321289,
})

function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value)
}

function isPoint(value) {
  return Boolean(value)
    && isFiniteNumber(value.x)
    && isFiniteNumber(value.y)
    && isFiniteNumber(value.z)
}

/** Blender/Gazebo Z-up local coordinates -> home-relative Three Y-up. */
export function blenderToThree(point, home = DEFAULT_HOME) {
  if (!isPoint(point) || !isPoint(home)) {
    throw new TypeError('无人机/原点必须包含有限的 x、y、z')
  }
  return {
    x: point.x - home.x || 0,
    y: point.z - home.z || 0,
    z: -(point.y - home.y) || 0,
  }
}

/**
 * 校验统一布局并保留原始 ID、角色、尺度和朝向。
 * 数量字段存在时必须与数组一致；dynamic 必须恰好一架且 ID 唯一。
 */
export function normalizeDroneLayout(raw, committedHome = null) {
  if (!raw || !Array.isArray(raw.drones)) {
    throw new Error('无人机布局缺少 drones 数组')
  }
  // 场景传入任务 home，与 PX4 轨迹共用；独立调用时使用清单自己的 home。
  const home = isPoint(committedHome) ? committedHome : raw.home
  if (!isPoint(home)) throw new Error('无人机布局缺少有效 home')

  for (const [field, actual] of [
    ['count', raw.drones.length],
    ['dynamic_count', raw.drones.filter(item => item?.dynamic === true).length],
  ]) {
    if (raw[field] !== undefined && raw[field] !== actual) {
      throw new Error(`无人机布局 ${field} 不一致`)
    }
  }

  const ids = new Set()
  const drones = raw.drones.map((item, index) => {
    const id = item?.id === undefined || item?.id === null ? '' : String(item.id).trim()
    if (!id) throw new Error(`第 ${index + 1} 架无人机缺少 ID`)
    if (ids.has(id)) throw new Error(`无人机 ID 重复：${id}`)
    ids.add(id)
    if (!isPoint(item)) throw new Error(`无人机 ${id} 坐标无效`)

    const scale = isFiniteNumber(item.scale) && item.scale > 0 ? item.scale : 1
    return {
      id,
      role: item.role || (item.dynamic === true ? 'px4_live' : 'display'),
      dynamic: item.dynamic === true,
      position: blenderToThree(item, home),
      yaw: isFiniteNumber(item.yaw_gazebo) ? item.yaw_gazebo : 0,
      scale,
    }
  })

  const dynamicCount = drones.filter(item => item.dynamic).length
  const displayCount = drones.length - dynamicCount
  if (dynamicCount !== 1) throw new Error('无人机布局必须恰好包含 1 架 dynamic')
  if (raw.display_count !== undefined && raw.display_count !== displayCount) {
    throw new Error('无人机布局 display_count 不一致')
  }

  return {
    home: { x: home.x, y: home.y, z: home.z },
    drones,
    dynamic: drones.find(item => item.dynamic),
    displays: drones.filter(item => !item.dynamic),
  }
}

/** 旧 manifest 只有 4 个远端静态 site；仅在新布局不可用时兜底。 */
export function dronesFromLegacySites(sites, home = DEFAULT_HOME) {
  if (!Array.isArray(sites)) return []
  const ids = new Set()
  const result = []
  sites.forEach((site, index) => {
    if (!site || site.dynamic === true || !isPoint(site)) return
    const id = String(site.site_id || site.id || `legacy_site_${index + 1}`)
    if (ids.has(id)) return
    ids.add(id)
    const position = blenderToThree(site, home)
    // 与旧网页一致，给静态 proxy 增加少量视觉离地高度。
    position.y += 0.25
    result.push({
      id,
      role: 'display',
      dynamic: false,
      position,
      yaw: 0,
      scale: 0.9,
      legacy: true,
    })
  })
  return result
}

/** 展示机持续旋转；真实机仅根据飞控 armed/落地状态调整转速。 */
export function rotorSpeedFor(status, dynamic = false) {
  if (!dynamic) return 18
  if (status?.armed !== true) return 2.5
  const onGround = status?.landed === true && status?.in_flight !== true
  return onGround ? 24 : 46
}
