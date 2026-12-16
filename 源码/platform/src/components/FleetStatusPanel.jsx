import React, { useState } from 'react'
import { Cpu, ShieldAlert, WifiOff } from 'lucide-react'
import { api } from '../store.jsx'
import { useFleetStatus } from '../orchardTelemetry.js'

const NAV_NAMES = {
  0: '手动', 4: 'HOLD', 14: 'OFFBOARD', 17: 'AUTO_RTL', 18: 'AUTO_LAND',
}

function droneState(drone) {
  if (!drone?.connected || drone?.status_stale || drone?.cache_stale) return '待接入 / 过期'
  if (drone.armed === false && drone.preflight_pass && drone.home_stable) return '就绪，未解锁'
  if (drone.armed === false) return '已连接，预检未完成'
  if (drone.landed === true) return '已落地'
  return drone.mission_state || '空中'
}

/** 只读机队列表；命令仍由原单机面板按确认流程发送。 */
export function FleetStatusPanel({ refreshMs = 4000 }) {
  const { fleet, error } = useFleetStatus(refreshMs)
  const [confirmRtl, setConfirmRtl] = useState(false)
  const [rtlResult, setRtlResult] = useState(null)
  const [sending, setSending] = useState(false)

  const requestFleetRtl = async () => {
    if (!confirmRtl) { setConfirmRtl(true); return }
    setSending(true)
    setError('')
    try {
      const result = await api('/api/live/fleet-rtl', {
        method: 'POST',
        body: JSON.stringify({ confirmation: 'CONFIRM_RTL' }),
      })
      setRtlResult(result)
      setConfirmRtl(false)
    } catch (err) {
      setError(err.message || '全场 RTL 请求失败；不要自动重复提交')
    } finally {
      setSending(false)
    }
  }

  const drones = fleet?.drones || []
  return <section className="panel fleet-status-panel" data-testid="fleet-status-panel">
    <div className="panel-head">
      <div><h2><Cpu size={17} />8 机独立状态</h2><p>按 drone_id / 机位隔离；未刷新不等于可执行任务</p></div>
      <div className="fleet-head-actions">
        <span className={`status-badge ${fleet?.fresh_count ? 'green' : 'neutral'}`}>
          {fleet?.fresh_count ?? 0}/{fleet?.fleet_count ?? 8} 新鲜
        </span>
        <button type="button" className={`button danger small${confirmRtl ? ' confirm' : ''}`}
          disabled={sending || !fleet?.available} onClick={requestFleetRtl}
          title="仅活动机群可用；第一次点击展开确认，第二次逐机发送一次 RTL，不会自动重试">
          <ShieldAlert size={14} />{sending ? '发送中…' : confirmRtl ? '再次点击确认全场 RTL' : '全场 RTL'}
        </button>
        {confirmRtl && <button type="button" className="button small" onClick={() => setConfirmRtl(false)}>取消</button>}
      </div>
    </div>
    {error && <div className="notice warning"><WifiOff size={15} />{error}</div>}
    <div className="fleet-drone-grid">
      {Array.from({ length: 8 }, (_, index) => {
        const expectedId = `uav_v2_${String(index + 1).padStart(2, '0')}`
        const drone = drones.find(item => item.drone_id === expectedId)
        const ready = drone?.connected && !drone?.status_stale && drone?.preflight_pass && drone?.home_stable && drone?.armed === false
        return <article key={expectedId} className={`fleet-drone-card${ready ? ' ready' : ''}${drone?.cache_stale ? ' stale' : ''}`}
          data-drone-id={expectedId} data-pad-id={drone?.pad_id || `UAV_${String(index + 1).padStart(2, '0')}`}>
          <header>
            <strong>{drone?.pad_id || `UAV_${String(index + 1).padStart(2, '0')}`}</strong>
            <span>{drone?.zone_id || `Z${index < 2 ? 1 : index < 4 ? 2 : index < 6 ? 3 : 4}`}</span>
          </header>
          <div className="fleet-drone-state">{droneState(drone)}</div>
          <dl>
            <dt>模式</dt><dd>{NAV_NAMES[drone?.nav_state] || drone?.nav_state || '—'}</dd>
            <dt>odom</dt><dd>{drone?.odom_fresh ? `${Number(drone.odom_age_s || 0).toFixed(2)} s` : '无新鲜数据'}</dd>
            <dt>home</dt><dd>{drone?.home_stable ? '稳定' : '未确认'}</dd>
            <dt>run</dt><dd className="mono">{drone?.run_id ? String(drone.run_id).slice(-19) : '—'}</dd>
          </dl>
          {drone?.home_stable_reason && <small title={drone.home_stable_reason}>{drone.home_stable_reason}</small>}
        </article>
      })}
    </div>
    {rtlResult && <p className="fleet-limit" data-testid="fleet-rtl-result">
      全场 RTL：已受理 {rtlResult.accepted_count}/{rtlResult.drone_count}，失败 {rtlResult.failed_count}；
      每机仅发送一次，超时请按 drone_id/request_id 查询，不自动重发。
    </p>}
    <p className="fleet-limit">不提供“8 机一起起飞”按钮；双舱模型已接入，但充电/干燥/换电流程尚未接入飞控或平台控制。Z1 中心维修站及其余三区电力/通信接口均为规划预留，未建设。</p>
  </section>
}
