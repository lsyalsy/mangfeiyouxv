import test from 'node:test'
import assert from 'node:assert/strict'
import {
  eventPosition, finiteNumber, formatBytes, formatMetricValue, nearestEventId,
  normalizeTrajectories, positionAt, replayEvents, trajectoryBounds, trajectoryDuration,
} from '../platform/src/experimentReplay.js'
import {
  experimentModeBadge, experimentModeTone, isHistoricalReplayExperiment,
  isValidRuntimeMode, readInitialRuntimeMode, RUNTIME_MODES,
} from '../platform/src/runtimeMode.js'

test('运行模式与实验模式标注明确区分实时/回放/离线', () => {
  assert.deepEqual(RUNTIME_MODES.map(mode => mode.id), [
    'realtime_simulation', 'historical_replay', 'offline_experiment',
  ])
  const historical = experimentModeBadge('historical_replay')
  assert.match(historical, /历史回放/)
  assert.match(historical, /非实时/)
  const offline = experimentModeBadge('offline_experiment')
  assert.match(offline, /离线实验/)
  assert.match(offline, /非实时/)
  const realtime = experimentModeBadge('realtime_simulation')
  assert.match(realtime, /归档/)
  assert.notEqual(realtime, '实时仿真')
  assert.equal(experimentModeTone('historical_replay'), 'orange')
  assert.equal(experimentModeTone('offline_experiment'), 'blue')
  assert.equal(isHistoricalReplayExperiment({ execution_mode: 'historical_replay' }), true)
  assert.equal(isHistoricalReplayExperiment({ is_historical_replay: true }), true)
  assert.equal(isHistoricalReplayExperiment({ execution_mode: 'offline_experiment' }), false)
})

test('初始运行模式优先读取 URL 参数，其次 localStorage，非法值忽略', () => {
  const store = new Map([['mango_runtime_mode', 'historical_replay']])
  globalThis.window = {
    localStorage: {
      getItem: key => (store.has(key) ? store.get(key) : null),
      setItem: (key, value) => store.set(key, value),
    },
    location: { href: 'http://127.0.0.1:8787/experiments?mode=offline_experiment' },
    history: { replaceState: () => {} },
  }
  assert.equal(readInitialRuntimeMode('?mode=realtime_simulation'), 'realtime_simulation')
  assert.equal(readInitialRuntimeMode('?mode=bad'), 'historical_replay')
  assert.equal(readInitialRuntimeMode(''), 'historical_replay')
  store.delete('mango_runtime_mode')
  assert.equal(readInitialRuntimeMode(''), null)
  assert.equal(isValidRuntimeMode('historical_replay'), true)
  assert.equal(isValidRuntimeMode('replay'), false)
  delete globalThis.window
})

test('轨迹归一化过滤非法点并按时间排序，保留多机与说明', () => {
  const normalized = normalizeTrajectories([
    {
      uav_id: 'UAV-02',
      points: [
        { t: 2, x: 2, y: 0, z: 0 },
        { t: 0, x: 0, y: 0, z: 0 },
        { t: 1, x: Number.NaN, y: 0, z: 0 },
        { t: 1, x: 1, y: 1, z: 1, phase: 'cruise' },
      ],
      note: '折线',
    },
    { uav_id: 'EMPTY', points: [] },
    { points: [{ t: 0, x: 5, y: 5, z: 0 }] },
  ])
  assert.equal(normalized.length, 2)
  assert.equal(normalized[0].uavId, 'UAV-02')
  assert.deepEqual(normalized[0].points.map(point => point.t), [0, 1, 2])
  assert.equal(normalized[0].points[1].phase, 'cruise')
  assert.equal(normalized[0].note, '折线')
  assert.equal(normalized[1].uavId, 'UAV-03')
  assert.equal(trajectoryDuration(normalized), 2)
})

test('轨迹插值在起止点钳制并在区间内线性插值', () => {
  const points = [
    { t: 0, x: 0, y: 0, z: 0 },
    { t: 2, x: 10, y: 20, z: 4 },
    { t: 4, x: 10, y: 30, z: 4 },
  ]
  assert.deepEqual(
    { x: positionAt(points, -1).x, y: positionAt(points, -1).y },
    { x: 0, y: 0 },
  )
  const mid = positionAt(points, 1)
  assert.equal(mid.x, 5)
  assert.equal(mid.y, 10)
  assert.equal(mid.z, 2)
  const late = positionAt(points, 3)
  assert.equal(late.x, 10)
  assert.equal(late.y, 25)
  assert.equal(positionAt(points, 99).y, 30)
  assert.equal(positionAt([], 1), null)
})

test('事件回退到所属无人机轨迹位置，事件按时间排序且空时间排最后', () => {
  const trajectories = normalizeTrajectories([
    { uav_id: 'UAV-01', points: [{ t: 0, x: 0, y: 0, z: 0 }, { t: 10, x: 10, y: 0, z: 0 }] },
    { uav_id: 'UAV-02', points: [{ t: 0, x: 0, y: 20, z: 0 }, { t: 10, x: 10, y: 20, z: 0 }] },
  ])
  const explicit = eventPosition({ x: 3, y: 4, z: 5, t: 1 }, trajectories)
  assert.deepEqual(explicit, { x: 3, y: 4, z: 5 })
  const fallback = eventPosition({ event_id: 'E2', t: 5, type: 'GOAL', uav_id: 'UAV-02' }, trajectories)
  assert.equal(fallback.x, 5)
  assert.equal(fallback.y, 20)
  const events = replayEvents([
    { event_id: 'E-NULL', t: null, type: 'NOTE' },
    { event_id: 'E-LATE', t: 8, type: 'GOAL' },
    { event_id: 'E-EARLY', t: 0, type: 'START' },
    { bad: true },
  ])
  assert.equal(events[0].event_id, 'E-EARLY')
  assert.equal(events[1].event_id, 'E-LATE')
  assert.equal(events.at(-1).t, null)
  assert.equal(nearestEventId(events, 0.01), 'E-EARLY')
  assert.equal(nearestEventId(events, 5), null)
})

test('轨迹范围覆盖轨迹与事件坐标，指标/字节格式化不编造', () => {
  const trajectories = normalizeTrajectories([
    { uav_id: 'UAV-01', points: [{ t: 0, x: 4, y: 4, z: 0 }, { t: 1, x: 36, y: 36, z: 2 }] },
  ])
  const bounds = trajectoryBounds(trajectories, [{ t: 0.5, x: 40, y: 10, z: 0, event_id: 'E', type: 'X' }])
  assert.equal(bounds.minX, 4)
  assert.equal(bounds.maxX, 40)
  assert.equal(bounds.minY, 4)
  assert.equal(bounds.maxY, 36)
  assert.equal(bounds.maxZ, 2)
  assert.equal(bounds.span, 36)
  assert.equal(formatMetricValue(1, 'ratio'), '1')
  assert.equal(formatMetricValue(25.6, 's'), '25.6 s')
  assert.equal(formatMetricValue(Number.NaN, 'm'), '—')
  assert.equal(formatBytes(512), '512 B')
  assert.equal(formatBytes(2048), '2.0 KB')
  assert.equal(finiteNumber(0), true)
  assert.equal(finiteNumber('0'), false)
})
