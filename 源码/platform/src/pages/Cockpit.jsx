import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Plane, Play, Pause, RotateCcw, ChevronDown, Radio, Battery,
  Navigation, Gauge, ArrowUpFromLine, Timer, Route as RouteIcon,
  Video, LockKeyhole, TriangleAlert, CheckCircle2, FileText, Maximize2,
} from 'lucide-react'
import { api, useApp, formatNumber } from '../store.jsx'
import { PageHeader, Button, Panel, StatusBadge, Notice, KeyValue, EmptyState, Select } from '../components/UI.jsx'
import OrchardScene from '../components/OrchardScene.jsx'
import { LineChart } from '../components/Charts.jsx'
import { LiveFlightPanel } from '../components/LiveFlightPanel.jsx'
import OrchardLiveTab from '../components/OrchardLiveTab.jsx'
import '../live.css'

export default function Cockpit() {
  const { data, runtimeMode, runtimeModes } = useApp()
  const liveTreeCount = data?.live_orchard?.tree_count
  const computeNode = runtimeModes?.compute_node
  const realtimeDegraded = runtimeMode === 'realtime_simulation' && computeNode && !computeNode.reachable
  const navigate = useNavigate()
  const [flight, setFlight] = useState(null)
  const [liveMode, setLiveMode] = useState('orchard')
  const [loading, setLoading] = useState(true)
  const [playing, setPlaying] = useState(false)
  const [progress, setProgress] = useState(0)
  const [speed, setSpeed] = useState(1)
  const rafRef = useRef(null)
  const lastTimeRef = useRef(0)
  const progressRef = useRef(0)

  useEffect(() => {
    api('/api/flight').then(setFlight).catch(() => {}).finally(() => setLoading(false))
  }, [])

  const points = flight?.track?.points || []
  const summary = flight?.summary || {}
  const trackWarning = flight?.track?.warning || ''
  const hasTrack = points.length > 0
  const hasSummary = Object.keys(summary).length > 0 && summary.ulog_duration_s !== undefined
  const duration = summary.ulog_duration_s || points.at(-1)?.t || 0
  const activeIndex = Math.max(0, Math.min(points.length - 1, Math.floor(progress * (points.length - 1))))
  const current = points[activeIndex]
  const speedMs = current ? Math.sqrt((current.vx || 0) ** 2 + (current.vy || 0) ** 2 + (current.vz || 0) ** 2) : 0
  const altitude = current ? Math.max(0, (summary.home_z_m || 0) - current.z) : 0
  const horizontalSpeed = current ? Math.hypot(current.vx || 0, current.vy || 0) : 0

  useEffect(() => {
    if (!playing) {
      cancelAnimationFrame(rafRef.current)
      return
    }
    lastTimeRef.current = performance.now()
    const tick = now => {
      const delta = (now - lastTimeRef.current) / 1000
      lastTimeRef.current = now
      progressRef.current = Math.min(1, progressRef.current + delta * speed / duration)
      setProgress(progressRef.current)
      if (progressRef.current >= 1) setPlaying(false)
      else rafRef.current = requestAnimationFrame(tick)
    }
    rafRef.current = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(rafRef.current)
  }, [playing, speed, duration])

  const togglePlay = () => {
    if (progress >= 1) {
      progressRef.current = 0
      setProgress(0)
    }
    setPlaying(value => !value)
  }
  const reset = () => {
    setPlaying(false)
    progressRef.current = 0
    setProgress(0)
  }
  const seek = value => {
    setPlaying(false)
    progressRef.current = Number(value)
    setProgress(Number(value))
  }

  const chartPoints = useMemo(() => points.filter((_, i) => i % 20 === 0), [points])
  const devices = data?.devices?.filter(d => d.type === 'drone') || []

  return <div className="page cockpit-page">
    <PageHeader eyebrow="FLIGHT OPERATIONS / 实时 SITL + 历史回放" title="飞行驾驶舱" description={`上方默认显示 ${formatNumber(liveTreeCount)} 株合成果园的 PX4 实时遥测与受限任务；下方为历史飞行日志回放，两者不会互相发送指令。`} actions={<>
      <StatusBadge tone="blue" dot>实时 / 回放分离</StatusBadge>
      <Button icon={FileText} onClick={() => navigate('/evidence')}>飞行证据</Button>
    </>} />

    {realtimeDegraded && <Notice tone="warning" title="计算节点不可达，实时仿真已降级">
      {computeNode.notice} 下方实时遥测区保持离线说明，不填充模拟数值；历史回放与离线实验仍可只读查看。
    </Notice>}

    <div className="sub-tabs cockpit-live-switch">
      <button className={liveMode === 'orchard' ? 'active' : ''} onClick={() => setLiveMode('orchard')}><Plane size={15} />果园实时任务</button>
      <button className={liveMode === 'empty' ? 'active' : ''} onClick={() => setLiveMode('empty')}><Radio size={15} />旧空场景控制</button>
    </div>
    {liveMode === 'orchard' ? <OrchardLiveTab compact /> : <LiveFlightPanel mode="empty" />}

    <div className="cockpit-divider" />
    <div className="cockpit-panel-title"><span>历史回放（非实时）· 2026-12-11 square</span><span>只读 ULog / 话题文本</span></div>
    <div className="cockpit-notice">
      {hasSummary ? <Notice tone="warning" title="这是空场景 square 航线，不是果园作业">
        最大相对 home 高度约 {formatNumber(summary.mission_max_altitude_above_home_z_m, 2)} m（任务段）；AUTO_RTL 先爬升，全程最大高度约 {formatNumber(summary.max_altitude_above_home_z_m, 2)} m，两者不能混写。
      </Notice> : <Notice tone="warning" title="历史飞行摘要文件缺失，回放已降级">
        flight_summary.json 未随仓库分发，任务段/全程高度与控制器结论不可用；页面不展示推测值，也不伪造轨迹曲线。
      </Notice>}
    </div>

    <div className="cockpit-layout">
      <aside className="cockpit-device-panel">
        <div className="cockpit-panel-title"><span>飞行器</span><span>{devices.length}</span></div>
        {devices.map((device, index) => <button key={device.id} className={`cockpit-device ${index === 0 ? 'selected' : ''}`} onClick={() => index !== 0 && navigate('/devices?device=' + device.id)}>
          <span className="drone-symbol"><Plane size={20} /></span>
          <div><strong>{device.name}</strong><small>{device.namespace || device.id}</small><span><i className="tiny-dot gray" />当前未连接</span></div>
          {index === 0 && (hasTrack ? <StatusBadge tone="green">有回放</StatusBadge> : <StatusBadge tone="neutral">证据缺失</StatusBadge>)}
        </button>)}
        <div className="cockpit-divider" />
        <div className="cockpit-panel-title"><span>历史架次</span></div>
        <button className="sortie-item active">
          <span className="sortie-icon"><CheckCircle2 size={16} /></span>
          <div><strong>square 起飞 / RTL</strong><small>2026-12-11 04:22:11</small><span>45.584 s · ULog 已归档</span></div>
        </button>
        <button className="sortie-item" onClick={() => navigate('/evidence')}>
          <span className="sortie-icon"><RotateCcw size={16} /></span>
          <div><strong>空中控制器重启</strong><small>2026-12-11 04:38:07</small><span>armed restart without home → RTL</span></div>
        </button>
        <button className="sortie-item" onClick={() => navigate('/devices?device=SITL-PX4-02')}>
          <span className="sortie-icon"><Radio size={16} /></span>
          <div><strong>三机只读隔离</strong><small>2026-12-11 11:20:20</small><span>未 Arm / 未起飞</span></div>
        </button>
        <div className="cockpit-help"><LockKeyhole size={15} /><p>实时控制仅允许空场景 SITL，并需编辑者/管理员权限与二次确认。这里的历史回放按钮不会发送 Arm、起飞、RTL 或急停指令。</p></div>
      </aside>

      <section className="cockpit-stage">
        <div className="cockpit-scene-wrap">
          {hasTrack ? <>
            <OrchardScene compact showFlight track={points} />
            <div className="cockpit-live-tag"><span className="replay-dot" />LOG REPLAY · SITL</div>
            <div className="cockpit-flight-overlay top-left">
              <span>PX4 LOCAL NED</span><strong>{current ? `X ${current.x.toFixed(2)}  Y ${current.y.toFixed(2)}` : '—'}</strong><small>非果园 ENU / UTM 坐标</small>
            </div>
            <div className="cockpit-flight-overlay top-right">
              <span>DATA SOURCE</span><strong>vehicle_local_position</strong><small>抽样轨迹 · {points.length} 点</small>
            </div>
            <div className="flight-instruments">
              <div><Gauge size={16} /><span>地速</span><strong>{horizontalSpeed.toFixed(2)}<small>m/s</small></strong></div>
              <div><ArrowUpFromLine size={16} /><span>相对高度</span><strong>{altitude.toFixed(2)}<small>m</small></strong></div>
              <div><Navigation size={16} /><span>三维速度</span><strong>{speedMs.toFixed(2)}<small>m/s</small></strong></div>
              <div><Timer size={16} /><span>日志时间</span><strong>{(current?.t || 0).toFixed(1)}<small>s</small></strong></div>
              <div><Battery size={16} /><span>电量</span><strong className="instrument-unavailable">未接入<small>—</small></strong></div>
            </div>
          </> : <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', background: '#f7faf6' }}>
            <EmptyState icon={RouteIcon} title="历史轨迹文件缺失，回放已降级" description={`${trackWarning || 'fmu_out_vehicle_local_position.txt 未随仓库分发'}；不使用估算轨迹或伪造曲线。`} />
          </div>}
        </div>
        <div className="replay-controls">
          <button className="replay-play" onClick={togglePlay} disabled={!hasTrack} aria-label={playing ? '暂停' : '播放'}>{playing ? <Pause size={19} /> : <Play size={19} />}</button>
          <button className="icon-button" onClick={reset} title="回到起点" disabled={!hasTrack}><RotateCcw size={16} /></button>
          <span className="replay-time">{hasTrack ? `${(progress * duration).toFixed(1)} / ${duration.toFixed(1)} s` : '— / — s'}</span>
          <input className="replay-range" type="range" min="0" max="1" step="0.001" value={progress} onChange={e => seek(e.target.value)} aria-label="回放进度" disabled={!hasTrack} />
          <Select value={speed} onChange={e => setSpeed(Number(e.target.value))} aria-label="回放速度" className="speed-select"><option value="0.5">0.5×</option><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></Select>
          <StatusBadge tone={playing ? 'blue' : 'neutral'}>{!hasTrack ? '无轨迹数据' : playing ? '回放中' : progress >= 1 ? '已完成' : '已暂停'}</StatusBadge>
        </div>
      </section>

      <aside className="cockpit-right-panel">
        <div className="cockpit-panel-title"><span>飞行摘要</span><FileText size={15} /></div>
        {hasSummary ? <div className="flight-result"><CheckCircle2 size={20} /><div><strong>控制器流程完成</strong><span>RTL → landed → disarmed</span></div></div> : <Notice tone="warning" title="摘要文件缺失">flight_summary.json 未随仓库分发，不显示完成结论。</Notice>}
        <KeyValue items={[
          { label: '总日志时长', value: `${formatNumber(summary.ulog_duration_s, 3)} s` },
          { label: 'Arm → Disarm', value: `${formatNumber(summary.disarmed_t_s - summary.armed_t_s, 3)} s` },
          { label: '水平范围', value: `${formatNumber(summary.horizontal_extent_m, 3)} m` },
          { label: '任务段最大高度', value: `${formatNumber(summary.mission_max_altitude_above_home_z_m, 3)} m` },
          { label: '全程最大高度', value: `${formatNumber(summary.max_altitude_above_home_z_m, 3)} m` },
          { label: 'home_z', value: `${formatNumber(summary.home_z_m, 3)} m（NED）` },
        ]} />
        <div className="cockpit-divider" />
        <div className="cockpit-panel-title"><span>航点</span><span>{flight?.route?.waypoints?.length || 0}</span></div>
        {flight?.route?.waypoints?.length ? <div className="waypoint-list">{flight.route.waypoints.map((wp, index) => <div key={wp.name} className={index === 0 ? 'active' : ''}>
          <span>{String(index + 1).padStart(2, '0')}</span><div><strong>{wp.name}</strong><small>x {wp.x.toFixed(2)} · y {wp.y.toFixed(2)} · z {wp.z.toFixed(2)}</small></div><em>{wp.hold_s}s</em>
        </div>)}</div> : <p className="live-hint">航点文件 waypoints.json 未随仓库分发。</p>}
        <p className="coordinate-warning"><TriangleAlert size={13} />{flight?.route?.comment}</p>
        <Button className="full-width" icon={Maximize2} onClick={() => navigate('/evidence')}>查看 ULog 与原始话题</Button>
      </aside>
    </div>

    <div className="cockpit-bottom-grid">
      <Panel title="高度与垂直速度" subtitle={chartPoints.length ? '从真实 local_position 文本抽样；横轴为日志相对秒' : '轨迹文件缺失，不绘制推算曲线'}>
        {chartPoints.length ? <LineChart height={180} labels={chartPoints.map(p => p.t.toFixed(0))} series={[
          { name: 'NED z（m）', data: chartPoints.map(p => p.z), color: '#39785b' },
          { name: 'vz（m/s）', data: chartPoints.map(p => p.vz), color: '#d99545' },
        ]} /> : <EmptyState compact icon={RouteIcon} title="轨迹数据缺失" description="fmu_out_vehicle_local_position.txt 未随仓库分发，未生成假曲线。" />}
      </Panel>
      <Panel title="实时视频 / 相机" subtitle="未接入仿真图像流或实拍视频">
        <EmptyState compact icon={Video} title="没有可显示的视频源" description="后续可接入 ROS 2 /camera/image_raw 或 WebRTC；当前不使用无关视频代替。" />
      </Panel>
      <Panel title="安全与控制边界" subtitle="实时指令只走认证 ROS 2 网关；历史回放区不发送 PX4 指令">
        <div className="safety-buttons"><Button disabled title="请使用上方实时任务操作"><LockKeyhole size={14} />实时起飞请用上方</Button><Button disabled title="请使用上方 RTL"><LockKeyhole size={14} />RTL 请用上方</Button><Button disabled variant="danger" title="本版本不提供空中 disarm/急停"><LockKeyhole size={14} />无空中 disarm</Button></div>
        <ul className="check-list"><li>历史记录：Offboard → AUTO_RTL 切换正常</li><li>落地检测主题修补已保留在 PX4 工作区</li><li>未验证：果园障碍、真实定位、多机冲突与失联处置</li></ul>
      </Panel>
    </div>
  </div>
}
