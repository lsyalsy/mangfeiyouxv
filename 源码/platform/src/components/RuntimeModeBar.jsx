import React from 'react'
import { Cpu, FlaskConical, History, Radio, TriangleAlert, Wifi, WifiOff } from 'lucide-react'
import { useApp } from '../store.jsx'
import { RUNTIME_MODES, modeMeta } from '../runtimeMode.js'

function modeIcon(id, size = 13) {
  if (id === 'realtime_simulation') return <Radio size={size} />
  if (id === 'historical_replay') return <History size={size} />
  return <FlaskConical size={size} />
}

export default function RuntimeModeBar() {
  const { runtimeMode, setRuntimeMode, runtimeModes, activeModeInfo } = useApp()
  const meta = modeMeta(runtimeMode)
  const modes = runtimeModes?.modes || []
  const compute = runtimeModes?.compute_node
  const isRealtime = runtimeMode === 'realtime_simulation'
  const degraded = isRealtime && compute ? !compute.reachable : isRealtime
  const statusText = (() => {
    if (runtimeMode === 'historical_replay') {
      return activeModeInfo?.notice
        || '历史回放（非实时/只读）：只回放已归档记录，不下发控制指令，不与实时遥测混流。'
    }
    if (runtimeMode === 'offline_experiment') {
      return activeModeInfo?.notice
        || '离线实验（非实时）：批处理结果只读展示，不代表实时仿真或实机飞行。'
    }
    if (degraded) {
      return compute?.notice
        || '计算节点不可达：实时仿真遥测不可用，页面仅展示降级说明与只读历史/离线证据，不生成假数据。'
    }
    return compute?.notice || activeModeInfo?.notice || '实时仿真计算节点在线，遥测由本机 SITL 控制网关提供。'
  })()

  return <section
    className={`runtime-mode-bar mode-${runtimeMode} ${degraded ? 'is-degraded' : ''}`}
    data-testid="runtime-mode-bar"
    data-runtime-mode={runtimeMode}
    aria-label="当前运行模式"
  >
    <div className="runtime-mode-main">
      <span className="runtime-mode-caption">当前运行模式</span>
      <div className="runtime-mode-switch" role="group" aria-label="切换运行模式">
        {RUNTIME_MODES.map(mode => {
          const info = modes.find(item => item.id === mode.id)
          const empty = info && info.available === false
          return <button
            key={mode.id}
            type="button"
            className={`${runtimeMode === mode.id ? 'active' : ''} ${empty ? 'is-empty' : ''}`}
            aria-pressed={runtimeMode === mode.id}
            onClick={() => setRuntimeMode(mode.id)}
            title={mode.description}
          >
            {modeIcon(mode.id)}
            <span>{mode.label}</span>
            {empty && <small>无数据</small>}
          </button>
        })}
      </div>
      <span className={`runtime-mode-chip tone-${meta.tone}`}>
        {degraded ? <WifiOff size={12} /> : runtimeMode === 'realtime_simulation' ? <Wifi size={12} /> : <Cpu size={12} />}
        {degraded ? '实时仿真降级' : meta.badge}
      </span>
    </div>
    <div className="runtime-mode-status" data-testid="runtime-mode-status" role="status">
      {runtimeMode === 'historical_replay' && <strong className="mode-strong">历史回放（非实时）</strong>}
      {runtimeMode === 'offline_experiment' && <strong className="mode-strong">离线实验（非实时）</strong>}
      {runtimeMode === 'realtime_simulation' && !degraded && <strong className="mode-strong">实时仿真 · 计算节点在线</strong>}
      {degraded && <strong className="mode-strong"><TriangleAlert size={14} />计算节点不可达 · 实时数据不可用</strong>}
      <span>{statusText}</span>
    </div>
  </section>
}
