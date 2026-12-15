import React from 'react'
import {
  Activity, CheckCircle2, Clock3, MapPin, Navigation, ShieldAlert, Wifi, WifiOff,
} from 'lucide-react'
import { Panel, StatusBadge, Notice } from './UI.jsx'
import LiveOrchardScene from './LiveOrchardScene.jsx'
import { LiveFlightPanel } from './LiveFlightPanel.jsx'
import { useLiveFlightStream, useOrchardMission } from '../orchardTelemetry.js'
import '../orchard-live.css'

function num(value, digits = 2) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '—'
}

export default function OrchardLiveTab({ compact = false }) {
  const stream = useLiveFlightStream()
  const { missionData, error: missionError } = useOrchardMission()
  const { status, track, stale, eventAgeS, streamOnline } = stream
  const connected = status?.connected === true
  const cached = !connected && status?.cached_status && typeof status.cached_status === 'object'
    ? status.cached_status : null
  const displayStatus = connected ? status : cached ? { ...cached, connected: false } : status
  const pose = displayStatus?.scene_pose
  const speed = Array.isArray(displayStatus?.velocity_ned)
    ? Math.hypot(...displayStatus.velocity_ned.filter(v => typeof v === 'number')) : null
  const waypoints = missionData?.mission?.waypoints_local || []
  const index = displayStatus?.waypoint_index ?? 0
  const state = displayStatus?.mission_state || 'OFFLINE'
  const runId = displayStatus?.run_id || ''
  const healthy = connected && !stale && displayStatus?.odom_fresh !== false && !displayStatus?.localization_fault

  return <div className={`orchard-live-tab ${compact ? 'is-compact' : ''}`}>
    <div className="orchard-live-workspace">
      <Panel className="orchard-live-scene-panel" flush
        title="SITE_03 实时数字果园"
        subtitle="地形 / 道路 / 4,921 株树与真实 PX4 位姿使用同一 home 局部坐标"
        action={<StatusBadge tone={healthy ? 'green' : connected ? 'orange' : 'neutral'} dot>
          {!connected ? 'SITL 离线' : displayStatus?.localization_fault ? '定位保护触发' : stale ? '遥测过期' : '实时数据正常'}
        </StatusBadge>}>
        <LiveOrchardScene status={displayStatus} track={track} missionData={missionData} stale={stale} />
        {!connected && <div className="orchard-offline-mask">
          <WifiOff size={18} />
          <div><strong>等待果园 SITL 控制栈</strong><span>运行 start_orchard_sitl.sh；打开网页不会自动解锁或起飞。</span></div>
        </div>}
        {connected && stale && <div className="orchard-stale-mask"><Clock3 size={15} />状态陈旧，禁止据此起飞；RTL 前请确认链路与飞机实际状态。</div>}
      </Panel>

      <aside className="orchard-live-side">
        <Panel title="飞行遥测" subtitle={streamOnline ? `SSE 已连接 · 最近事件 ${num(eventAgeS, 1)} s 前` : 'SSE 未连接 · 使用 HTTP 状态兜底'} flush
          action={streamOnline ? <Wifi size={14} className="text-green" /> : <WifiOff size={14} className="muted" />}>
          <div className="orchard-instrument-grid">
            <div><span>{stale ? '历史相对 home 高度' : '相对 home 高度'}</span><strong data-testid="telemetry-altitude">{num(pose?.up_m)}<small>m</small></strong></div>
            <div><span>三维速度</span><strong>{num(speed)}<small>m/s</small></strong></div>
            <div><span>东向 / 北向</span><strong className="coord">{num(pose?.east_m)} / {num(pose?.north_m)}</strong></div>
            <div><span>机头 / 航点</span><strong className="coord">{num(pose?.yaw_ned_rad, 3)} rad · {index}/{waypoints.length || 7}</strong></div>
          </div>
          <div className="orchard-health-rows">
            <span><Activity size={13} />odom <b className={displayStatus?.odom_fresh ? 'ok' : 'warn'}>{displayStatus?.odom_fresh ? `新鲜 ${num(displayStatus.odom_age_s, 2)} s` : '过期 / 等待'}</b></span>
            <span><MapPin size={13} />home <b className={displayStatus?.home_stable ? 'ok' : 'warn'}>{displayStatus?.home_stable ? '10 s 稳定' : '等待稳定'}</b></span>
            <span><Navigation size={13} />模式 <b>{displayStatus?.nav_state_name || '—'}</b></span>
            <span><ShieldAlert size={13} />failsafe <b className={displayStatus?.failsafe || displayStatus?.localization_fault ? 'warn' : 'ok'}>{displayStatus?.localization_fault ? '定位故障锁存' : displayStatus?.failsafe ? 'ACTIVE' : '无'}</b></span>
          </div>
          <div className="orchard-run-line"><span className="mono">{runId || 'NO_RUN'}</span><span>seq {displayStatus?.odom_seq ?? '—'}</span></div>
          {displayStatus?.home_stable_reason && <p className="live-hint"><Clock3 size={13} />{displayStatus.home_stable_reason}</p>}
        </Panel>

        <LiveFlightPanel mode="orchard" stream={stream} missionData={missionData} dock />

        <Panel title="主路往返航线" subtitle="服务端批准的 7 个点；网页不能改写坐标" flush>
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

    <div className="orchard-live-notes">
      <Notice tone="warning" title="合成场景与安全边界">
        4,921 株和 2 倍尺度来自最终 Blender 场景，不是实测果园；未做真实 DEM 配准。树木使用简化树干/树冠碰撞包络，并非高模枝叶碰撞；没有真实避障，航线净空检查也不等于作业安全认证。
      </Notice>
      <Notice tone="info" title="两端展示的区别">
        Gazebo 显示完整果园、x500 动力学和原始三维渲染；本页显示同一 PX4 位姿驱动的轻量实例化场景与累计轨迹，不嵌入 Gazebo 视频。每个控制 run 只允许一次任务，重飞需重启 SITL 栈。
      </Notice>
    </div>
  </div>
}
