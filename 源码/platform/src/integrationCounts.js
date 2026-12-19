// 接入中心设备计数：合并 MySQL 设备档案与运行时 MQTT 设备时按统一身份去重。
// 身份优先级：统一设备 ID；缺少 ID 或跨来源 ID 不同时回退到“名称 + 主机/位置”。

function text(value) {
  return String(value ?? '').trim().toLowerCase()
}

export function deviceIdentity(device) {
  const id = text(device?.id ?? device?.device_id)
  const name = text(device?.name)
  const host = text(device?.host ?? device?.hostname ?? device?.location ?? device?.namespace)
  return { id, nameHost: name ? `${name}|${host}` : '' }
}

export function dedupeDevices(devices = []) {
  const seenIds = new Set()
  const seenNameHost = new Set()
  const result = []
  for (const device of devices) {
    if (!device || typeof device !== 'object') continue
    const { id, nameHost } = deviceIdentity(device)
    if ((id && seenIds.has(id)) || (nameHost && seenNameHost.has(nameHost))) continue
    result.push(device)
    if (id) seenIds.add(id)
    if (nameHost) seenNameHost.add(nameHost)
  }
  return result
}

export function protocolMatches(device, protocolId) {
  if (protocolId === 'ROS2') return String(device?.protocol || '').startsWith('ROS2')
  return device?.protocol === protocolId
}

export function countProtocolDevices(devices = [], protocolId) {
  return dedupeDevices(devices).filter(device => protocolMatches(device, protocolId)).length
}
