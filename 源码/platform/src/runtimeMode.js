export const RUNTIME_MODES = [
  {
    id: 'realtime_simulation',
    label: '实时仿真',
    badge: '实时仿真',
    tone: 'green',
    description: '本机 SITL 实时遥测与受限任务',
  },
  {
    id: 'historical_replay',
    label: '历史回放',
    badge: '历史回放（非实时）',
    tone: 'orange',
    description: '只读回放归档轨迹与事件，非实时',
  },
  {
    id: 'offline_experiment',
    label: '离线实验',
    badge: '离线实验（非实时）',
    tone: 'blue',
    description: '批处理实验结果与指标，非实时',
  },
]

export const RUNTIME_MODE_IDS = RUNTIME_MODES.map(mode => mode.id)
export const STORAGE_KEY = 'mango_runtime_mode'

export function modeMeta(id) {
  return RUNTIME_MODES.find(mode => mode.id === id) || RUNTIME_MODES[0]
}

export function isValidRuntimeMode(value) {
  return RUNTIME_MODE_IDS.includes(value)
}

export function experimentModeBadge(executionMode) {
  if (executionMode === 'historical_replay') return '历史回放（非实时）'
  if (executionMode === 'offline_experiment') return '离线实验（非实时）'
  if (executionMode === 'realtime_simulation') return '实时仿真记录（归档只读）'
  return executionMode ? String(executionMode) : '未知模式'
}

export function experimentModeTone(executionMode) {
  if (executionMode === 'historical_replay') return 'orange'
  if (executionMode === 'offline_experiment') return 'blue'
  if (executionMode === 'realtime_simulation') return 'green'
  return 'neutral'
}

/** 历史回放必须显著标注“历史回放（非实时）”，不得只写“回放”。 */
export function isHistoricalReplayExperiment(item) {
  return item?.execution_mode === 'historical_replay' || item?.is_historical_replay === true
}

export function readInitialRuntimeMode(search = '') {
  try {
    const fromQuery = new URLSearchParams(search).get('mode')
    if (isValidRuntimeMode(fromQuery)) return fromQuery
  } catch { /* 忽略非法 URL */ }
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (isValidRuntimeMode(stored)) return stored
  } catch { /* 隐私模式或测试环境 */ }
  return null
}

export function persistRuntimeMode(mode) {
  if (!isValidRuntimeMode(mode)) return
  try { window.localStorage.setItem(STORAGE_KEY, mode) } catch { /* ignore */ }
  try {
    const url = new URL(window.location.href)
    if (url.searchParams.has('mode')) {
      url.searchParams.set('mode', mode)
      window.history.replaceState({}, '', url)
    }
  } catch { /* ignore */ }
}
