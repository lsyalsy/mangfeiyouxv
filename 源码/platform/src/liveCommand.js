export const EMPTY_WORLD_START = Object.freeze({
  frame: 'home_relative_ned',
  takeoff_altitude_m: 5,
  altitude_m: 5,
  radius_m: 10,
  speed_mps: 2.0,
  hold_s: 2.0,
  geofence_radius_m: 40,
  max_altitude_m: 20,
  waypoint_timeout_s: 45,
})

/** 网页只能选择服务端已批准的 mission_id，不能提交任意坐标。 */
export function buildStartPayload({ orchard, missionId, initialStart = EMPTY_WORLD_START }) {
  if (orchard) {
    return {
      mission_id: missionId,
      safety_ack: 'ORCHARD_SYNTHETIC_SITL',
    }
  }
  return { safety_ack: 'EMPTY_WORLD_SITL', ...initialStart }
}

export function buildCommandBody({ action, requestId, confirmation, startPayload }) {
  return {
    action,
    request_id: requestId,
    confirmation,
    ...(action === 'start' ? startPayload : {}),
  }
}
