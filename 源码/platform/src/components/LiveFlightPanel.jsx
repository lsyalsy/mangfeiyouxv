import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  Plane, Wifi, WifiOff, Play, Pause, RotateCcw, ShieldCheck,
  RefreshCw, RadioTower, ScrollText, CheckCircle2, XCircle, Clock3,
} from 'lucide-react'
import { api, useApp, formatDate } from '../store.jsx'
import { Button, Panel, StatusBadge, Notice, Modal, KeyValue } from './UI.jsx'
import { buildCommandBody, buildStartPayload } from '../liveCommand.js'
import { isLiveStatusStale } from '../liveTelemetry.js'

const CONFIRM = {
  start: ['CONFIRM_SITL_TAKEOFF', '确认解锁、起飞并执行四个局部航点'],
  pause: ['CONFIRM_PAUSE', '确认在当前位置暂停航点任务'],
  resume: ['CONFIRM_RESUME', '确认继续执行原航点'],
  rtl: ['CONFIRM_RTL', '确认中止任务并请求 PX4 自动返航降落'],
}

const initialStart = {
  frame: 'home_relative_ned', takeoff_altitude_m: 5, geofence_radius_m: 40,
  max_altitude_m: 20, waypoint_timeout_s: 60, default_hold_s: 2,
  waypoints: [
    { name: 'north', x: 10, y: 0, relative_z: 5, hold_s: 2 },
    { name: 'north_east', x: 10, y: 10, relative_z: 5, hold_s: 2 },
    { name: 'east', x: 0, y: 10, relative_z: 5, hold_s: 2 },
    { name: 'home_above', x: 0, y: 0, relative_z: 5, hold_s: 2 },
  ],
}

function number(value, digits = 2) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '—'
}

export function LiveFlightPanel({ mode = 'empty', stream = null, missionData = null, dock = false }) {
  const { user, toast, data } = useApp()
  const liveTreeCount = data?.live_orchard?.tree_count
  const canControl = user?.role === 'EDITOR' || user?.role === 'ADMIN'
  const orchard = mode === 'orchard'
  const [pollingStatus, setPollingStatus] = useState(null)
  const [mqtt, setMqtt] = useState(null)
  const [mqttRows, setMqttRows] = useState([])
  const [audit, setAudit] = useState([])
  const [loading, setLoading] = useState(true)
  const [action, setAction] = useState(null)
  const [ack, setAck] = useState(false)
  const [busy, setBusy] = useState(false)
  const [lastCommand, setLastCommand] = useState(null)
  const [requestId, setRequestId] = useState(null)
  const [attempted, setAttempted] = useState(false)
  const inFlight = useRef(false)
  const auditAllowed = useRef(canControl)
  const streamRef = useRef(stream)
  streamRef.current = stream

  const loadStatus = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    try {
      const result = await api('/api/live/status')
      setPollingStatus(result)
    } catch (error) {
      if (!streamRef.current) setPollingStatus({ connected: false, error: error.message })
    } finally {
      setLoading(false)
      inFlight.current = false
    }
  }, [])

  const loadAudit = useCallback(async () => {
    if (!auditAllowed.current) return
    try {
      const result = await api('/api/live/audit?limit=12')
      setAudit(result.items || [])
    } catch (error) {
      if (error.status === 403) auditAllowed.current = false
    }
  }, [])

  const loadMqtt = useCallback(async () => {
    try {
      const result = await api('/api/live/mqtt')
      setMqtt(result)
      const device = result.devices?.[0]
      if (device?.id) {
        const telemetry = await api(`/api/live/mqtt/${encodeURIComponent(device.id)}/telemetry?limit=6`)
        setMqttRows(telemetry.items || [])
      }
    } catch { /* 状态区显示未连接，不影响飞行控制 */ }
  }, [])

  useEffect(() => {
    loadStatus()
    loadMqtt()
    loadAudit()
    const timer = setInterval(() => {
      if (!document.hidden && !streamRef.current) loadStatus()
    }, 1800)
    const auditTimer = setInterval(() => { if (!document.hidden) loadAudit() }, 8000)
    const mqttTimer = setInterval(() => { if (!document.hidden) loadMqtt() }, 5000)
    return () => { clearInterval(timer); clearInterval(auditTimer); clearInterval(mqttTimer) }
  }, [loadStatus, loadAudit, loadMqtt])

  const status = stream?.status || pollingStatus
  const connected = status?.connected === true
  const live = connected ? status : null
  const cached = !connected && status?.cached_status && typeof status.cached_status === 'object'
    ? status.cached_status : null
  const state = live?.mission_state || 'OFFLINE'
  const stale = stream?.stale ?? isLiveStatusStale(status)
  const isPaused = state === 'PAUSED'
  const canPause = ['TAKEOFF', 'NAVIGATE', 'HOLD'].includes(state)
  const canResume = isPaused && !stale
  const canStart = connected && !stale && !live?.mission_started && live?.armed === false
    && live?.preflight_pass === true && live?.home_stable === true
    && live?.odom_fresh === true && live?.status_fresh !== false
    && live?.telemetry_fresh !== false && !live?.localization_fault
    && (!orchard || missionData?.available)
  const canRtl = connected && (live?.mission_active || live?.armed === true)
  const home = live?.home_ned
  const pos = live?.position_ned
  const relativeAlt = live?.scene_pose?.frame === 'relative_home_enu_three_yup'
    ? live.scene_pose.up_m
    : home && pos ? home[2] - pos[2] : null
  const waypointCount = orchard
    ? missionData?.mission?.summary?.waypoint_count || 7
    : live?.waypoint_count || 4
  const startPayload = buildStartPayload({
    orchard,
    missionId: missionData?.mission?.id,
    initialStart,
  })
  const speed = Array.isArray(live?.velocity_ned)
    ? Math.hypot(...live.velocity_ned.filter(v => typeof v === 'number')) : null

  const disabledReason = kind => {
    if (!canControl) return '当前为只读账号，需要 EDITOR 或 ADMIN 权限'
    if (!connected) return orchard
      ? '果园控制网关未连接或状态已过期；请先启动果园实时仿真，RTL 需在网关恢复后使用'
      : '控制网关未连接；请先启动空场景 SITL 控制栈'
    if (kind === 'start' && stale) return '状态已过期或飞控遥测不新鲜；禁止据此启动，请先恢复 SITL 状态链'
    if (kind === 'resume' && stale) return '状态已过期，禁止继续旧航点；请直接请求 RTL'
    if (kind === 'start' && live?.mission_started) return '每个网关运行只允许一个架次；重新飞行请重启 SITL 栈'
    if (kind === 'start' && live?.armed !== false) return '必须先确认 disarmed 且 preflight/home/odom 满足条件'
    if (kind === 'start' && live?.home_stable !== true) return '等待连续 10 秒静止定位与稳定 home 检查'
    if (kind === 'start' && live?.localization_fault) return '已锁存定位异常；请停止并重新检查 SITL，不能再次起飞'
    if (kind === 'start' && orchard && !missionData?.available) return '果园航线未通过服务端校验或尚未加载'
    if (kind === 'pause' && !canPause) return '仅 TAKEOFF / NAVIGATE / HOLD 可暂停'
    if (kind === 'resume' && !canResume) return '仅 PAUSED 状态可继续'
    if (kind === 'rtl' && !canRtl) return '当前没有活动任务，且 PX4 明确为 disarmed'
    return ''
  }

  const openCommand = kind => {
    setAction(kind)
    setAck(false)
    setAttempted(false)
    setRequestId(`web-${Date.now()}-${crypto.randomUUID().slice(0, 12)}`)
  }

  const closeCommand = () => {
    if (busy) return
    setAction(null)
    setRequestId(null)
    setAttempted(false)
  }

  const reconcile = async id => {
    const result = await api(`/api/live/requests/${encodeURIComponent(id)}`)
    setLastCommand({
      request_id: id,
      status: result.status,
      detail: result.reason || result.detail || '已查询到该 request_id 的真实处理记录',
    })
    return result
  }

  const submit = async () => {
    if (!action || !requestId || busy) return
    setBusy(true)
    const id = requestId
    try {
      if (attempted) {
        // 重试始终复用原 ID。已有终态只查询；只有回执仍在队列中或网关
        // 明确无记录时，才允许同 ID 重放，绝不会生成第二个飞行动作 ID。
        let existing = null
        let queryError = null
        try {
          existing = await reconcile(id)
        } catch (error) {
          queryError = error
        }
        if (existing && ['EXECUTED', 'REJECTED', 'ERROR', 'UNKNOWN_INTERRUPTED'].includes(existing.status)) {
          toast(`原 request_id 已有结果：${existing.status}`, existing.status === 'UNKNOWN_INTERRUPTED' ? 'warning' : 'info')
          if (existing.status === 'UNKNOWN_INTERRUPTED') {
            setLastCommand({ request_id: id, status: existing.status, detail: existing.reason })
            setAction(null)
            setRequestId(null)
            setAttempted(false)
            await loadStatus()
            return
          }
        } else {
          if (queryError && queryError.status !== 404) throw queryError
          const result = await api('/api/live/command', {
            method: 'POST',
            body: buildCommandBody({
              action, requestId: id, confirmation: CONFIRM[action][0], startPayload,
            }),
          })
          setLastCommand({ request_id: id, status: result.status, detail: result.detail || result.delivery })
          toast('已按原 request_id 幂等重放，未生成新的飞行指令')
        }
      } else {
        setAttempted(true)
        const body = buildCommandBody({
          action, requestId: id, confirmation: CONFIRM[action][0], startPayload,
        })
        const result = await api('/api/live/command', { method: 'POST', body })
        setLastCommand({ request_id: id, status: result.status, detail: result.detail || result.delivery })
        toast(result.status === 'EXECUTED' ? '命令已由 ROS 控制节点执行' : '命令已接收，正在执行；请观察 PX4 实际状态')
      }
      setAction(null)
      setRequestId(null)
      setAttempted(false)
      await Promise.all([loadStatus(), loadAudit()])
    } catch (error) {
      setLastCommand({ request_id: id, status: 'UNKNOWN_OR_ERROR', detail: error.message })
      toast(`${error.message} 请用原 request_id 查询，勿生成新的起飞/RTL 请求。`, 'error')
      try {
        await reconcile(id)
      } catch {
        // 查询仍不可用时保留弹窗和原 ID；下一次点击只做同一 ID 的安全重放。
      }
      await loadStatus()
    } finally {
      setBusy(false)
    }
  }

  return <section className={`live-panel-wrap ${dock ? 'is-docked' : ''}`}>
    <div className={`live-banner ${connected ? 'is-online' : 'is-offline'}`}>
      <div className="live-banner-icon">{connected ? <Wifi size={19} /> : <WifiOff size={19} />}</div>
      <div><strong>实时 PX4 SITL · {orchard ? 'SITE_03 合成果园' : '空场景'}</strong><span>{orchard ? `${liveTreeCount != null ? Number(liveTreeCount).toLocaleString('zh-CN') : '—'} 株仅用于合成展示；1 架 x500 真实 SITL 动力学，树木为简化碰撞包络、无真实避障` : '不是果园航线，不是 HITL/真机；指令经认证代理进入 ROS 2 Offboard 网关'}</span></div>
      <StatusBadge tone={connected ? 'green' : 'neutral'} dot>{connected ? '控制网关已连接' : '控制网关未连接'}</StatusBadge>
      <Button size="sm" variant="ghost" icon={RefreshCw} onClick={loadStatus} loading={loading}>刷新</Button>
    </div>

    {!connected && <Notice tone="warning" title="没有可用的实时飞控状态">
      {status?.error || '尚未启动 SITL 控制栈。'}
      {cached ? ` 下方缓存来自 ${cached.run_id || '上一运行'}，缓存年龄 ${number(cached.cache_age_s, 0)} 秒，仅可查看，不能用于解锁操作。` : orchard ? ' 请先运行“启动果园实时仿真”，等待 preflight、odom 和 home_stable 全部就绪。' : ' 启动 scripts/live/start_sitl_stack.sh 后等待 preflight、odom 和 home_stable 全部就绪。'}
    </Notice>}
    {connected && stale && <Notice tone="warning" title="实时飞控状态已过期">
      状态年龄或 PX4 新鲜度超过安全阈值；禁止启动或继续旧航点。若飞机正在执行任务，请在确认链路后优先请求 RTL。
    </Notice>}

    {live?.mission_started && <Notice tone="info" title={`架次 ${live.run_id} · ${state}`}>
      启动后不能重复 Arm/起飞。任务完成或 FAILED 后，请以 PX4 landed=true 且 armed=false 为准。
      {live.failure_reason ? ` 最近原因：${live.failure_reason}` : ''}
    </Notice>}

    <div className="live-grid">
      <Panel title="飞行器实时状态" subtitle="字段来自 PX4 vehicle_status / vehicle_odometry / vehicle_land_detected" flush>
        <div className="live-state-grid">
          {[
            ['解锁 armed', live?.armed === null || live?.armed === undefined ? '—' : live.armed ? 'ARMED' : 'DISARMED', live?.armed ? 'orange' : 'green'],
            ['飞行模式', live?.nav_state_name || '—', 'blue'],
            ['preflight', live?.preflight_pass === true ? 'PASS' : live?.preflight_pass === false ? '未通过' : '—', live?.preflight_pass ? 'green' : 'neutral'],
            ['定位', live?.odom_fresh ? `新鲜 · ${number(live.odom_age_s, 2)}s` : '过期/无效', live?.odom_fresh ? 'green' : 'orange'],
            ['飞控状态链', live?.status_fresh === false ? 'VehicleStatus 陈旧' : live?.status_fresh ? `新鲜 · ${number(live.status_age_s, 2)}s` : '—', live?.status_fresh === false ? 'red' : 'green'],
            ['落地检测', live?.landed === true ? 'LANDED' : live?.landed === false ? 'IN AIR' : '—', 'neutral'],
            ['failsafe', live?.failsafe ? 'ACTIVE' : 'false', live?.failsafe ? 'red' : 'green'],
          ].map(([label, value, tone]) => <div className="live-state-item" key={label}>
            <span>{label}</span><StatusBadge tone={tone}>{value}</StatusBadge>
          </div>)}
        </div>
        <div className="live-instruments">
          <div><span>相对 home 高度</span><strong>{relativeAlt === null ? '—' : number(Math.max(0, relativeAlt))}<small>m</small></strong></div>
          <div><span>三维速度</span><strong>{speed === null ? '—' : number(speed)}<small>m/s</small></strong></div>
          <div><span>NED X / Y</span><strong className="live-coord">{pos ? `${number(pos[0])} / ${number(pos[1])}` : '—'}</strong></div>
          <div><span>home 稳定</span><strong className="live-text">{live?.home_stable ? '是' : '等待'}</strong></div>
        </div>
        {live?.home_stable_reason && <p className="live-hint"><Clock3 size={13} />{live.home_stable_reason}</p>}
        {!live && cached && <div className="live-cache">缓存：armed={String(cached.armed ?? '—')} · {cached.nav_state_name || '—'} · {cached.mission_state || '—'} · {formatDate(cached.server_time ? new Date(cached.server_time * 1000).toISOString() : null)}</div>}
      </Panel>

      <Panel title="任务与操作" subtitle={orchard ? `${missionData?.mission?.summary?.label || 'SITE_03 主路往返'} · ${waypointCount} 点 / 12 m / 70 m 围栏` : '启动参数：相对 home 的 10 m 正方形 / 5 m 高度 / 40 m 水平围栏'} flush>
        <div className="live-mission-progress">
          <div className={`live-mission-state ${state === 'FAILED' ? 'is-failed' : ''}`}><Plane size={19} /><strong>{state}</strong></div>
          <span>航点 <b>{live?.waypoint_index ?? '—'}</b> / {orchard ? waypointCount : live?.waypoint_count ?? 4}</span>
        </div>
        <div className="live-progress-track"><i style={{ width: `${live?.waypoint_count ? Math.min(100, live.waypoint_index / live.waypoint_count * 100) : 0}%` }} /></div>
        <KeyValue items={[
          { label: '当前航点', value: live?.current_waypoint?.name || '—' },
          { label: '任务活跃', value: live?.mission_active ? '是，设定点/保护逻辑运行中' : '否' },
          { label: '定位保护', value: live?.localization_fault ? `故障锁存 · ${number(live.max_observed_position_jump_m, 2)} m` : `正常 · 最大帧间 ${number(live?.max_observed_position_jump_m, 3)} m` },
          { label: '数据序列', value: live?.odom_seq ? `#${live.odom_seq} · ${number(live.odom_age_s, 2)} s` : '—' },
          { label: '紧急 RTL 标记', value: live?.emergency_rtl ? '已触发过' : '无' },
          { label: '最近命令', value: lastCommand ? `${lastCommand.status} · ${lastCommand.request_id}` : '本次页面尚未发送命令' },
        ]} />
        <div className="live-actions">
          <Button variant="primary" icon={Play} disabled={!canStart || !canControl} title={disabledReason('start')} onClick={() => openCommand('start')}>启动安全任务</Button>
          <Button icon={Pause} disabled={!canPause || !canControl} title={disabledReason('pause')} onClick={() => openCommand('pause')}>暂停</Button>
          <Button icon={RotateCcw} disabled={!canResume || !canControl} title={disabledReason('resume')} onClick={() => openCommand('resume')}>继续</Button>
          <Button variant="danger" icon={ShieldCheck} disabled={!canRtl || !canControl} title={disabledReason('rtl')} onClick={() => openCommand('rtl')}>请求 RTL</Button>
        </div>
        {!canControl && <p className="live-hint">只读账号可查看状态；发送指令需要编辑者或管理员。</p>}
        {canControl && !connected && <p className="live-hint">{disabledReason('start')}</p>}
        {lastCommand?.detail && <p className="live-command-detail">{lastCommand.detail}</p>}
      </Panel>
    </div>

    <div className="live-bottom-grid">
      <Panel title="MQTT 接入" subtitle="仅环境遥测与只读飞行状态；MQTT 不参与飞行指令" flush>
        <div className="live-mqtt-summary">
          <RadioTower size={18} className={mqtt?.connected ? 'text-green' : 'muted'} />
          <div><strong>{mqtt?.connected ? 'Broker 已连接' : 'Broker 未连接/未启动'}</strong><span>{mqtt?.broker || '127.0.0.1:18830'} · {mqtt?.storage || '等待状态'}</span></div>
          <StatusBadge tone={mqtt?.connected ? 'green' : 'neutral'}>{mqtt?.flight_read_only === false ? '检查权限' : 'flight 只读'}</StatusBadge>
        </div>
        <div className="live-mqtt-counts"><span>接受 <b>{mqtt?.accepted ?? '—'}</b></span><span>拒绝 <b>{mqtt?.rejected ?? '—'}</b></span><span>去重 <b>{mqtt?.duplicates ?? '—'}</b></span></div>
        {mqtt?.state_stale && <p className="live-hint">状态文件已 {number(mqtt.state_age_s, 0)} s 未刷新，桥接可能已退出。</p>}
        {mqttRows.length > 0 && <div className="live-mqtt-rows">
          {mqttRows.slice(-3).reverse().map((row, index) => <div key={`${row.received_at}-${index}`}>
            <span>{formatDate(row.received_at)}</span>
            <b>{row.payload?.temperature ?? '—'}°C</b>
            <b>{row.payload?.humidity ?? '—'}%</b>
            <b>{row.payload?.wind_speed ?? '—'} m/s</b>
          </div>)}
          <small>SIMULATED_NODE · 本地 JSONL 最近消息，不是实测环境数据</small>
        </div>}
        {mqtt?.last_error && <p className="live-hint">{mqtt.last_error}</p>}
      </Panel>
      <Panel title="控制审计" subtitle="最近请求；完整记录见 results/live_control/<run>/control_audit.jsonl" flush action={<ScrollText size={15} />}>
        <div className="live-audit-list">
          {audit.length ? audit.slice(0, 8).map((item, index) => <div key={`${item.request_id}-${item.time}-${index}`}>
            {item.decision === 'rejected' || item.decision === 'error' ? <XCircle size={13} className="text-red" /> : <CheckCircle2 size={13} className="text-green" />}
            <span><strong>{item.action}</strong> · {item.decision}<small>{item.request_id}</small></span>
            <time>{formatDate(item.time ? item.time * 1000 : null)}</time>
          </div>) : <p className="live-hint">暂无审计记录，或当前角色无权查看。</p>}
        </div>
      </Panel>
    </div>

    <Modal open={!!action} onClose={closeCommand} title={`确认${action === 'start' ? '启动 SITL 任务' : action?.toUpperCase?.()}`}
      description="请求将发送到当前连接的 PX4 SITL 控制网关，不会发送到真实飞控。"
      footer={<><Button onClick={closeCommand} disabled={busy}>取消</Button><Button variant={action === 'rtl' ? 'danger' : 'primary'} loading={busy} disabled={action === 'start' && !ack} onClick={submit}>{attempted ? '查询 / 用原 ID 重试' : '确认并发送'}</Button></>}>
      <Notice tone={action === 'rtl' ? 'warning' : 'info'} title={CONFIRM[action]?.[1]}>
        {action === 'start' ? '流程将先连续发送位置设定点，再请求 Offboard 和 Arm。若 preflight、定位、home 或围栏检查不满足，网关会拒绝。' : action === 'rtl' ? '停止航点设定点并请求 PX4 AUTO_RTL。只有 landed=true 且 armed=false 才显示完成；RTL 不是万能保护。' : 'HTTP 超时不等于未执行；重试会复用同一 request_id，先查回执再决定是否幂等重放，不会生成新的飞行动作。'}
      </Notice>
      {requestId && <p className="live-modal-note">request_id：{requestId}{attempted ? ' · 已提交过，后续重试沿用此 ID' : ''}</p>}
      {action === 'start' && <label className="live-ack"><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)} /><span>我确认当前是<strong>{orchard ? '合成芒果园 PX4 SITL' : '空场景 PX4 SITL'}</strong>，不是真机、HITL、真实果园测绘或喷施设备；已知树木仅有简化碰撞包络、无真实避障。</span></label>}
      <p className="live-modal-note">操作人：{user?.display_name || user?.username} · 模式：SITL_ONLY · 请求将写入平台与网关审计</p>
    </Modal>
  </section>
}

export default LiveFlightPanel
