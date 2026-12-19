import React from 'react'
import {
  Activity, CheckCircle2, Clock3, MapPin, Navigation, ShieldAlert, Wifi, WifiOff,
} from 'lucide-react'
import { Panel, StatusBadge, Notice } from './UI.jsx'
import LiveOrchardScene from './LiveOrchardScene.jsx'
import { LiveFlightPanel } from './LiveFlightPanel.jsx'
import { FleetStatusPanel } from './FleetStatusPanel.jsx'
import { useLiveFlightStream, useOrchardMission, useFleetStatus } from '../orchardTelemetry.js'
import { useApp, formatNumber } from '../store.jsx'
import '../orchard-live.css'

function num(value, digits = 2) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '—'
}

export default function OrchardLiveTab({ compact = false }) {
  const { data } = useApp()
  const liveTreeCount = data?.live_orchard?.tree_count
  const stream = useLiveFlightStream()
  const { status, track, stale, eventAgeS, streamOnline } = stream
  const { missionData, error: missionError } = useOrchardMission(status?.mission_id || null)
  const { fleet } = useFleetStatus()
  const connected = status?.connected === true
  const cached = !connected && status?.cached_status && typeof status.cached_status === 'object'
    ? status.cached_status : null
  const displayStatus = connected ? status : cached ? { ...cached, connected: false } : status
  // 缓存只用于说明“上次发生过什么”，不得填入当前实时仪表或被当成现在的定位。
  const liveStatus = connected ? status : null
  const currentPose = connected && !stale ? liveStatus?.scene_pose : null
  const pose = currentPose
  const speed = connected && !stale && Array.isArray(liveStatus?.velocity_ned)
    ? Math.hypot(...liveStatus.velocity_ned.filter(v => typeof v === 'number')) : null
  const waypoints = missionData?.mission?.waypoints_local || []
  const index = liveStatus?.waypoint_index ?? 0
  const state = connected ? (liveStatus?.mission_state || 'UNKNOWN') : 'OFFLINE'
  const runId = displayStatus?.run_id || ''
  const healthy = connected && !stale && liveStatus?.odom_fresh !== false && !liveStatus?.localization_fault

  return <div className={`orchard-live-tab ${compact ? 'is-compact' : ''}`}>
    <div className="orchard-live-workspace">
      <Panel className="orchard-live-scene-panel" flush
        title="SITE_03 实时数字果园"
        subtitle={`地形 / 道路 / ${formatNumber(liveTreeCount)} 株树与真实 PX4 位姿使用同一 home 局部坐标`}
        action={<StatusBadge tone={healthy ? 'green' : connected ? 'orange' : 'neutral'} dot>
          {!connected ? 'SITL 离线' : displayStatus?.localization_fault ? '定位保护触发' : stale ? '遥测过期' : '实时数据正常'}
        </StatusBadge>}>
        <div className="orchard-scene-stack">
          <LiveOrchardScene status={displayStatus} fleet={fleet} track={track} missionData={missionData} stale={stale} />
          {!connected && <div className="orchard-offline-mask">
            <WifiOff size={18} />
            <div><strong>等待果园 SITL 控制栈</strong><span>运行 start_orchard_sitl.sh；打开网页不会自动解锁或起飞。</span></div>
          </div>}
          {connected && stale && <div className="orchard-stale-mask"><Clock3 size={15} />状态陈旧，禁止据此起飞；RTL 前请确认链路与飞机实际状态。</div>}
        </div>
      </Panel>

      <aside className="orchard-live-side">
        <Panel title="飞行遥测" subtitle={streamOnline ? `SSE 已连接 · 最近事件 ${num(eventAgeS, 1)} s 前` : 'SSE 未连接 · 使用 HTTP 状态兜底'} flush
          action={streamOnline ? <Wifi size={14} className="text-green" /> : <WifiOff size={14} className="muted" />}>
          <div className="orchard-instrument-grid">
            <div><span>{!connected ? '当前高度（离线）' : stale ? '当前高度（过期）' : '相对 home 高度'}</span><strong data-testid="telemetry-altitude">{num(pose?.up_m)}<small>m</small></strong></div>
            <div><span>三维速度</span><strong>{num(speed)}<small>m/s</small></strong></div>
            <div><span>东向 / 北向</span><strong className="coord">{num(pose?.east_m)} / {num(pose?.north_m)}</strong></div>
            <div><span>机头 / 航点</span><strong className="coord">{num(pose?.yaw_ned_rad, 3)} rad · {index}/{waypoints.length || '—'}</strong></div>
          </div>
          <div className="orchard-health-rows">
            <span><Activity size={13} />odom <b className={!connected || stale || !liveStatus?.odom_fresh ? 'warn' : 'ok'}>{!connected ? '离线 / 无当前数据' : liveStatus?.odom_fresh ? `新鲜 ${num(liveStatus.odom_age_s, 2)} s` : '过期 / 等待'}</b></span>
            <span><MapPin size={13} />home <b className={liveStatus?.home_stable ? 'ok' : 'warn'}>{!connected ? '未验证' : liveStatus?.home_stable ? '10 s 稳定' : '等待稳定'}</b></span>
            <span><Navigation size={13} />模式 <b>{connected ? (liveStatus?.nav_state_name || '—') : 'OFFLINE'}</b></span>
            <span><ShieldAlert size={13} />failsafe <b className={liveStatus?.failsafe || liveStatus?.localization_fault ? 'warn' : connected ? 'ok' : 'warn'}>{!connected ? '未知 / 网关离线' : liveStatus?.localization_fault ? '定位故障锁存' : liveStatus?.failsafe ? 'ACTIVE' : '无'}</b></span>
          </div>
          <div className="orchard-run-line"><span className="mono">{runId ? `${connected ? 'RUN' : 'LAST_CACHE'} ${runId}` : 'NO_RUN'}</span><span>{connected ? `seq ${liveStatus?.odom_seq ?? '—'}` : 'seq —'}</span></div>
          {!connected && cached && <p className="live-hint">仅保留上次运行 {cached.mission_state || '状态未知'} / armed={String(cached.armed ?? '—')} 的缓存摘要；当前位置、速度、home 与 failsafe 均未知。</p>}
          {connected && liveStatus?.home_stable_reason && <p className="live-hint"><Clock3 size={13} />{liveStatus.home_stable_reason}</p>}
        </Panel>

        <LiveFlightPanel mode="orchard" stream={stream} missionData={missionData} dock />

        <Panel title={missionData?.mission?.id?.includes('V3') ? '主路完整回归 V3 · 双舱'
            : missionData?.mission?.baseline ? '主路完整回归 V2' : '主路往返航线'}
          subtitle={missionData?.mission?.baseline
            ? `${waypoints.length || '—'} 点回归基线，非四区作业航线；网页不能改写坐标`
            : `服务端批准的 ${waypoints.length || '—'} 个点；网页不能改写坐标`} flush>
          <div className="orchard-route-list" data-testid="orchard-route-list">
            {waypoints.map((wp, wpIndex) => {
              const done = ['COMPLETE', 'RTL'].includes(state) || wpIndex < index
              const active = !['COMPLETE', 'RTL', 'FAILED', 'OFFLINE'].includes(state) && wpIndex === index
              return <div key={wp.name} className={`${done ? 'done' : ''} ${active ? 'active' : ''}`}>
                <span>{done ? <CheckCircle2 size={13} /> : String(wpIndex + 1).padStart(2, '0')}</span>
                <div><strong>{wp.name}</strong><small>E {num(wp.east_m, 1)} · N {num(wp.north_m, 1)} · {num(wp.up_m, 0)} m</small></div>
                {active && <em>{state}</em>}
              </div>
            })}
            {!waypoints.length && <p className="live-hint">{missionError || '正在读取已批准航线…'}</p>}
          </div>
        </Panel>
      </aside>
    </div>

    <FleetStatusPanel />

    <div className="orchard-live-notes">
      <Notice tone="warning" title="合成场景与安全边界">
        {formatNumber(liveTreeCount)} 株和 2 倍尺度来自最终 Blender 场景，不是实测果园；未做真实 DEM 配准。树木使用简化树干/树冠碰撞包络，并非高模枝叶碰撞；没有真实避障，航线净空检查也不等于作业安全认证。
      </Notice>
      <Notice tone="info" title="两端展示的区别">
        Gazebo 显示完整果园、x500 动力学和原始三维渲染；本页显示同一 PX4 位姿驱动的轻量实例化场景与累计轨迹，不嵌入 Gazebo 视频。每个控制 run 只允许一次任务，重飞需重启 SITL 栈。
      </Notice>
    </div>
  </div>
}
