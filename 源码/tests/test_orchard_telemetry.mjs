import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { appendTrackPoint, readScenePose, readFreshScenePose, isLiveStatusStale } from '../platform/src/liveTelemetry.js'
import { buildCommandBody, buildStartPayload } from '../platform/src/liveCommand.js'
import { countProtocolDevices, dedupeDevices } from '../platform/src/integrationCounts.js'
import { tableNeedsScrollHint } from '../platform/src/responsive.js'
import {
  blenderToThree, dronesFromLegacySites, normalizeDroneLayout, rotorSpeedFor,
} from '../platform/src/droneLayout.js'

const pose = (runId, seq, x = 1, y = 2, z = 3) => ({
  run_id: runId,
  odom_seq: seq,
  scene_pose: {
    frame: 'relative_home_enu_three_yup',
    scene_x: x, scene_y: y, scene_z: z,
    up_m: y,
  },
})

test('accepts only explicitly framed Three home-relative poses', () => {
  assert.equal(readScenePose(pose('r1', 1)).scene_x, 1)
  assert.equal(readScenePose({ scene_pose: { ...pose('r1', 1).scene_pose, frame: 'raw_ned' } }), null)
  assert.equal(readScenePose({ scene_pose: { ...pose('r1', 1).scene_pose, scene_x: null } }), null)
  assert.equal(readScenePose(null), null)
})

test('stale cached pose cannot drive live drone model but remains available to track', () => {
  const status = pose('r1', 9, 14.2, -0.37, -8.1)
  assert.equal(readScenePose(status).scene_y, -0.37)
  assert.equal(readFreshScenePose(status, false).scene_y, -0.37)
  assert.equal(readFreshScenePose(status, true), null)
  const track = appendTrackPoint(undefined, status)
  assert.equal(track.points.length, 1)
  assert.equal(track.points[0].y, -0.37)
})

test('track appends unique increasing odom sequence without rebuilding run identity', () => {
  let track = appendTrackPoint(undefined, pose('r1', 1))
  track = appendTrackPoint(track, pose('r1', 2, 4, 5, 6))
  const previous = track
  track = appendTrackPoint(track, pose('r1', 2, 99, 99, 99))
  assert.equal(track, previous)
  track = appendTrackPoint(track, pose('r1', 1))
  assert.equal(track.points.length, 2)
  assert.deepEqual(track.points[1], { x: 4, y: 5, z: 6, seq: 2 })
  assert.equal(track.lastSeq, 2)
})

test('new run clears old track and starts a new sequence baseline', () => {
  let track = appendTrackPoint(undefined, pose('r1', 100))
  track = appendTrackPoint(track, pose('r1', 101))
  track = appendTrackPoint(track, pose('r2', 3))
  assert.equal(track.runId, 'r2')
  assert.equal(track.points.length, 1)
  assert.equal(track.points[0].seq, 3)
  track = appendTrackPoint(track, pose('r1', 102))
  assert.equal(track.runId, 'r1')
  assert.equal(track.points.length, 1)
})

test('orchard start sends only whitelisted mission identity and ack', () => {
  const payload = buildStartPayload({ orchard: true, missionId: 'ORCHARD_SITE03_ROAD_LOOP_V1' })
  assert.deepEqual(payload, {
    mission_id: 'ORCHARD_SITE03_ROAD_LOOP_V1',
    safety_ack: 'ORCHARD_SYNTHETIC_SITL',
  })
  const body = buildCommandBody({
    action: 'start', requestId: 'req-1', confirmation: 'CONFIRM_SITL_TAKEOFF', startPayload: payload,
  })
  assert.equal(body.mission_id, 'ORCHARD_SITE03_ROAD_LOOP_V1')
  assert.equal(body.safety_ack, 'ORCHARD_SYNTHETIC_SITL')
  assert.equal(body.waypoints, undefined)
  assert.equal(body.geofence_radius_m, undefined)
  assert.equal(body.altitude_m, undefined)
})

test('empty-world start retains its original explicit mission', () => {
  const initialStart = { waypoints: [{ x: 10 }], altitude_m: 5 }
  const payload = buildStartPayload({ orchard: false, initialStart })
  assert.equal(payload.safety_ack, 'EMPTY_WORLD_SITL')
  assert.equal(payload.altitude_m, 5)
  assert.equal(payload.waypoints.length, 1)
  const pause = buildCommandBody({ action: 'pause', requestId: 'r2', confirmation: 'CONFIRM_PAUSE', startPayload: payload })
  assert.deepEqual(pause, { action: 'pause', request_id: 'r2', confirmation: 'CONFIRM_PAUSE' })
})

test('heartbeat cannot make frozen telemetry fresh', () => {
  const live = { connected: true, odom_fresh: true, server_time: 100 }
  assert.equal(isLiveStatusStale(live, 1000), false)
  assert.equal(isLiveStatusStale(live, 6500), true)
  assert.equal(isLiveStatusStale({ ...live, cache_stale: true }, 500), true)
  assert.equal(isLiveStatusStale({ ...live, status_stale: true }, 500), true)
  assert.equal(isLiveStatusStale({ ...live, status_fresh: false }, 500), true)
  assert.equal(isLiveStatusStale({ ...live, telemetry_fresh: false }, 500), true)
  assert.equal(isLiveStatusStale({ ...live, status_age_s: 9 }, 500), true)
  assert.equal(isLiveStatusStale({ ...live, status_age_s: 0.4 }, 500), false)
  const current = { ...live, schema: 'mango-live-flight-v1', status_fresh: true, telemetry_fresh: true }
  assert.equal(isLiveStatusStale(current, 500), false)
  assert.equal(isLiveStatusStale({ ...current, telemetry_fresh: undefined }, 500), true)
  assert.equal(isLiveStatusStale({ connected: false, cached_status: {} }, 500), true)
})

test('track window is bounded and keeps newest points', () => {
  let track = appendTrackPoint(undefined, pose('r1', 0), 4)
  for (let seq = 1; seq <= 8; seq += 1) {
    track = appendTrackPoint(track, pose('r1', seq, seq, 2, 3), 4)
  }
  assert.equal(track.points.length, 4)
  assert.deepEqual(track.points.map(p => p.seq), [5, 6, 7, 8])
})

test('drone layout converts Blender/Gazebo coordinates relative to committed home', () => {
  const home = { x: 10, y: -20, z: 3 }
  assert.deepEqual(blenderToThree({ x: 12, y: -18, z: 5 }, home), {
    x: 2, y: 2, z: -2,
  })
  const raw = {
    home,
    drones: [
      { id: 'live', dynamic: true, x: 10, y: -20, z: 3.5, yaw_gazebo: 0.25, scale: 1 },
      { id: 'display', dynamic: false, x: 13, y: -24, z: 4, yaw_gazebo: -0.5, scale: 0.88 },
    ],
  }
  const layout = normalizeDroneLayout(raw, home)
  assert.equal(layout.dynamic.position.y, 0.5)
  assert.equal(layout.displays[0].position.x, 3)
  assert.equal(layout.displays[0].position.y, 1)
  assert.equal(layout.displays[0].position.z, 4)
  assert.equal(layout.displays[0].yaw, -0.5)
  assert.equal(layout.displays[0].scale, 0.88)
  assert.equal(normalizeDroneLayout(raw, { ...home, x: 9 }).displays[0].position.x, 4)
  assert.throws(() => blenderToThree({ x: 0, y: 0, z: null }, home), /有限/)
})

test('committed v2 layout has four zones, eight unique pads and one current dynamic', () => {
  const url = new URL('../scene/showcase/sculta_orchard_trial/live_web/drone_layout_v2.json', import.meta.url)
  const raw = JSON.parse(readFileSync(url, 'utf8'))
  const layout = normalizeDroneLayout(raw)
  assert.equal(layout.zones.length, 4)
  assert.equal(layout.drones.length, 8)
  assert.equal(new Set(layout.drones.map(d => d.id)).size, 8)
  assert.equal(new Set(layout.drones.map(d => d.padId)).size, 8)
  assert.equal(layout.dynamic.padId, 'UAV_01')
  assert.equal(layout.displays.length, 7)
  assert.equal(layout.dynamic.position.x, 0)
  assert.equal(layout.dynamic.position.z, 0)
  raw.zones.forEach(zone => assert.equal(zone.pads.length, 2))
  layout.drones.forEach(drone => {
    assert.ok(Number.isFinite(drone.position.x))
    assert.ok(Number.isFinite(drone.position.y))
    assert.ok(Number.isFinite(drone.position.z))
    assert.match(drone.padId, /^UAV_0[1-8]$/)
  })
  const duplicate = structuredClone(raw)
  duplicate.drones[1].id = duplicate.drones[0].id
  assert.throws(() => normalizeDroneLayout(duplicate), /重复/)
  const twoDynamic = structuredClone(raw)
  twoDynamic.drones[1].dynamic = true
  twoDynamic.dynamic_count = 2
  assert.throws(() => normalizeDroneLayout(twoDynamic), /恰好/)
  const invalidJson = readFileSync(url, 'utf8')
  assert.doesNotMatch(invalidJson, /(?:Infinity|NaN)/)
})

test('R7 historical layout remains unchanged and is not reused as v2', () => {
  const url = new URL('../scene/showcase/sculta_orchard_trial/drone_layout.json', import.meta.url)
  const raw = JSON.parse(readFileSync(url, 'utf8'))
  const layout = normalizeDroneLayout(raw)
  assert.equal(layout.drones.length, 8)
  assert.equal(layout.dynamic.id, 'uav_live_01')
  assert.equal(layout.displays.length, 7)
  assert.equal(raw.schema, 'mango-drone-layout-v1')
})

test('legacy sites remain a four-display fallback without duplicating dynamic home', () => {
  const home = { x: 14.960386, y: -15.149575, z: 0.321289 }
  const sites = [
    { site_id: 'SITE_01', x: 1, y: 2, z: 3, dynamic: false },
    { site_id: 'SITE_02', x: 4, y: 5, z: 6, dynamic: false },
    { site_id: 'SITE_03', ...home, dynamic: true },
    { site_id: 'SITE_04', x: 7, y: 8, z: 9 },
    { site_id: 'SITE_05', x: 10, y: 11, z: 12 },
  ]
  const displays = dronesFromLegacySites(sites, home)
  assert.equal(displays.length, 4)
  assert.equal(new Set(displays.map(d => d.id)).size, 4)
  assert.ok(displays.every(d => !d.dynamic && d.legacy))
  assert.equal(displays[0].position.y, 3 - home.z + 0.25)
})

test('current orchard copy and manifest describe simplified collisions and road overlay', () => {
  const root = fileURLToPath(new URL('..', import.meta.url))
  const tab = readFileSync(`${root}/platform/src/components/OrchardLiveTab.jsx`, 'utf8')
  const panel = readFileSync(`${root}/platform/src/components/LiveFlightPanel.jsx`, 'utf8')
  const manifest = JSON.parse(readFileSync(`${root}/scene/showcase/sculta_orchard_trial/live_web/manifest.json`, 'utf8'))
  assert.match(tab, /简化树干\/树冠碰撞包络/)
  assert.doesNotMatch(tab, /树木无碰撞/)
  assert.doesNotMatch(panel, /树木无碰撞/)
  assert.match(manifest.grass.coverage, /all 4284 terrain\.obj triangles/)
  assert.match(manifest.drone_layout, /drone_layout_v[23]\.json/)
  assert.equal(manifest.flight_validation.run_id, '20261215_081218')
  assert.match(manifest.flight_validation.scope, /not a new flight after final display\/grass changes/)
  const scene = readFileSync(`${root}/platform/src/components/LiveOrchardScene.jsx`, 'utf8')
  assert.match(scene, /scene-drone-label/)
  assert.match(scene, /visibleDroneLabels/)
})

test('scene starts at full-orbit overview and exposes independent road/dock/drone layers', () => {
  const root = fileURLToPath(new URL('..', import.meta.url))
  const scene = readFileSync(`${root}/platform/src/components/LiveOrchardScene.jsx`, 'utf8')
  assert.match(scene, /useState\('overview'\)/)
  assert.match(scene, /const overviewDirection = overviewPosition\.clone\(\)\.normalize\(\)/)
  assert.match(scene, /overviewFitDistance = fitTerrainToDirection\(overviewDirection\)/)
  assert.match(scene, /controls\.maxDistance = Math\.max\(5200, overviewFitDistance \* 2\.4\)/)
  assert.match(scene, /FogExp2\('#dfe9e4', 0\.00008\)/)
  for (const key of ['trees', 'roads', 'route', 'docks', 'drones']) {
    assert.match(scene, new RegExp(`checked=\\{layers\\.${key}\\}`), `缺少 ${key} 图层开关`)
    assert.match(scene, new RegExp(`toggleLayer\\('${key}'\\)`), `缺少 ${key} 图层切换`)
  }
  assert.match(scene, /pathGroup\.visible = currentLayers\.roads/)
  assert.match(scene, /infrastructure\.visible = currentLayers\.docks/)
  assert.match(scene, /droneLayer\.visible = currentLayers\.drones/)
  assert.match(scene, /obj\.userData\.legacyRoad\) obj\.visible = false/)
  assert.match(scene, /title="道路网总览（自动隐藏树冠）"/)
})

test('published public and dist manifests carry the same historical flight scope', () => {
  const root = fileURLToPath(new URL('..', import.meta.url))
  const source = JSON.parse(readFileSync(
    `${root}/scene/showcase/sculta_orchard_trial/live_web/manifest.json`, 'utf8'))
  for (const release of ['platform/public/live-orchard', 'platform/dist/live-orchard']) {
    const path = `${root}/${release}/manifest.json`
    assert.ok(existsSync(path), `缺少发布清单 ${path}`)
    const manifest = JSON.parse(readFileSync(path, 'utf8'))
    assert.equal(manifest.flight_validation.run_id, source.flight_validation.run_id)
    assert.equal(manifest.flight_validation.run_id, '20261215_081218')
    assert.match(manifest.flight_validation.scope, /not a new flight after final display\/grass changes/)
    assert.equal(manifest.drone_layout, source.drone_layout)
    assert.equal(manifest.static_drone_policy, source.static_drone_policy)
  }
})

test('R7 rotor evidence remains a historical 32-entity record, not current v2 scene proof', () => {
  const root = fileURLToPath(new URL('..', import.meta.url))
  const evidence = JSON.parse(readFileSync(
    `${root}/results/orchard_live/evidence/display_rotor_samples_final_r3_bound.json`, 'utf8'))
  const summary = evidence.summary
  const motion = summary.rotor_motion_by_entity
  const models = summary.rotor_model_by_entity
  const entities = Object.keys(motion)
  assert.equal(entities.length, 32)
  assert.equal(new Set(entities).size, 32)
  assert.ok(entities.every(entity => Number.isFinite(motion[entity].moving_samples)))
  const displays = entities.filter(entity => models[entity] === 'uav_display')
  const x500 = entities.filter(entity => models[entity] === 'x500_live')
  assert.equal(displays.length, 28)
  assert.equal(x500.length, 4)
  assert.ok(displays.every(entity => motion[entity].moving_samples >= 2))
})

test('rotor animation keeps displays turning and speeds up armed/live drones', () => {
  assert.equal(rotorSpeedFor(null, false), 18)
  assert.ok(rotorSpeedFor(null, true) > 0)
  assert.ok(rotorSpeedFor({ armed: true, landed: true }, true)
    > rotorSpeedFor({ armed: false }, true))
  assert.ok(rotorSpeedFor({ armed: true, landed: false }, true)
    > rotorSpeedFor({ armed: true, landed: true }, true))
})

test('table scroll hint only appears when content exceeds container', () => {
  assert.equal(tableNeedsScrollHint(801, 358), true)
  assert.equal(tableNeedsScrollHint(358, 358), false)
  assert.equal(tableNeedsScrollHint(359, 358), false)
  assert.equal(tableNeedsScrollHint(360, 358), true)
})

test('responsive CSS keeps tabs horizontal, tables readable and 3D overlays bounded on mobile', () => {
  const styles = readFileSync(new URL('../platform/src/styles.css', import.meta.url), 'utf8')
  const orchardCss = readFileSync(new URL('../platform/src/orchard-live.css', import.meta.url), 'utf8')
  assert.match(styles, /\.summary-tabs, \.sub-tabs \{[^}]*overflow-x: auto;[^}]*flex-wrap: nowrap;/)
  assert.match(styles, /\.summary-tabs button, \.sub-tabs button \{[^}]*flex: 0 0 auto;[^}]*white-space: nowrap;/)
  assert.match(styles, /\.metric-foot \{[^}]*white-space: normal;[^}]*overflow: visible;/)
  assert.match(styles, /@media \(max-width: 820px\) \{[\s\S]*\.table-wrap\.is-scrollable::before/)
  assert.match(styles, /@media \(max-width: 600px\) \{[\s\S]*\.data-table th, \.data-table td \{ padding: 9px 10px; white-space: nowrap; \}/)
  // 离线/陈旧遮罩与三维场景放在同一层叠容器内，避免按页面初始包含块错位或盖住面板标题。
  assert.match(orchardCss, /\.orchard-scene-stack \{ position: relative; \}/)
  assert.match(orchardCss, /\.orchard-offline-mask \{[^}]*top: 82px;/)
  assert.match(orchardCss, /\.orchard-stale-mask \{[^}]*top: 82px;/)
  assert.match(orchardCss, /@media \(max-width: 720px\) \{[\s\S]*\.live-orchard-scene \{ height: 480px; min-height: 480px; \}/)
  assert.match(orchardCss, /@media \(max-width: 720px\) \{[\s\S]*\.orchard-offline-mask \{[^}]*left: 14px;[^}]*right: 58px;[^}]*top: auto;[^}]*bottom: 156px;[^}]*transform: none;[^}]*max-width: none;/)
})

test('optimized M300 model stays under 10 MiB and wires Meshopt decoder', () => {
  const sceneSource = readFileSync(new URL('../platform/src/components/LiveOrchardScene.jsx', import.meta.url), 'utf8')
  assert.match(sceneSource, /meshopt_decoder\.module\.js/)
  assert.match(sceneSource, /setMeshoptDecoder\(MeshoptDecoder\)/)
  const modelUrl = new URL('../platform/public/live-orchard/m300_animated.glb', import.meta.url)
  assert.ok(existsSync(modelUrl))
  const size = statSync(modelUrl).size
  assert.ok(size < 10 * 1024 * 1024, `m300_animated.glb 应小于 10 MiB，当前 ${size}`)
  const manifest = JSON.parse(readFileSync(
    new URL('../platform/public/live-orchard/manifest.json', import.meta.url), 'utf8'))
  assert.equal(manifest.m300_model_optimization.optimized_bytes, size)
  assert.match(manifest.m300_model_optimization.original_sha256, /^53eedbc7/)
})

test('integration counts dedupe same MQTT device across MySQL and runtime lists', () => {
  const mysqlDevice = {
    id: 'MQTT-SIM-01', name: '模拟果园环境节点 01', protocol: 'MQTT',
    origin: 'REGISTERED_MYSQL', location: '本机模拟；非真实样地',
  }
  const runtimeDevice = {
    id: 'MQTT-SIM-01', name: '模拟果园环境节点 01', protocol: 'MQTT',
    origin: 'MQTT_SIMULATED', location: '本机模拟；非真实样地',
  }
  assert.equal(dedupeDevices([mysqlDevice, runtimeDevice]).length, 1)
  assert.equal(countProtocolDevices([mysqlDevice, runtimeDevice], 'MQTT'), 1)
  // 不同来源 ID 不同但名称+主机/位置一致时仍按同一设备去重
  const mysqlDifferentId = { ...mysqlDevice, id: 'DEV-20261219-ABCDEF' }
  assert.equal(countProtocolDevices([mysqlDifferentId, runtimeDevice], 'MQTT'), 1)
  // 名称+主机不同或设备确实不同时不能误合并
  assert.equal(countProtocolDevices([
    { id: 'MQTT-A', name: '模拟节点', protocol: 'MQTT', location: 'host-a' },
    { id: 'MQTT-B', name: '模拟节点', protocol: 'MQTT', location: 'host-b' },
  ], 'MQTT'), 2)
  // HTTP / ROS 2 同样按统一 ID 去重
  assert.equal(countProtocolDevices([
    { id: 'DEV-HTTP-1', name: 'HTTP 节点', protocol: 'HTTP' },
    { id: 'DEV-HTTP-1', name: 'HTTP 节点', protocol: 'HTTP' },
  ], 'HTTP'), 1)
  assert.equal(countProtocolDevices([
    { id: 'SITL-PX4-01', name: 'PX4 仿真机 01', protocol: 'ROS2 / uXRCE-DDS' },
    { id: 'SITL-PX4-01', name: 'PX4 仿真机 01', protocol: 'ROS2' },
  ], 'ROS2'), 1)
})
