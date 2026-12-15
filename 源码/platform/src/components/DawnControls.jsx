import React, { useEffect, useRef, useState } from 'react'
import { ArrowDown, ArrowUp, ChevronsUpDown, ShieldAlert } from 'lucide-react'

/*
 * 交互参考：DawnUI 07·12 Sort Header / 07·30 Guarded Switch。
 * Required Notice: Copyright 2026 清晨方白晓 (Fang Baixiao in the morning)
 * 作者已向本项目维护者确认可完全使用；此处为 React 重写，不是原始 DOM 脚本。
 * 保留来源与上述声明，不将 DawnUI 演示数据或全局样式带入项目。
 */

export function SortableHeader({ label, column, sort, onSort, align = 'left' }) {
  const active = sort?.column === column
  const direction = active ? sort.direction : null
  return <th aria-sort={active ? (direction === 'asc' ? 'ascending' : 'descending') : 'none'}>
    <button
      type="button"
      className={`sortable-header ${active ? 'is-active' : ''} align-${align}`}
      onClick={() => onSort(column)}
      title={`按${label}排序：升序 / 降序 / 恢复原顺序`}
    >
      <span>{label}</span>
      {active ? (direction === 'asc' ? <ArrowUp size={13} /> : <ArrowDown size={13} />)
        : <ChevronsUpDown size={12} className="sort-idle" />}
    </button>
  </th>
}

/**
 * 对停用/降级等危险操作增加“先解锁，再确认”的两步保护。
 * 解锁状态 5 秒后自动收回；Esc 收回；不代替后端权限和最后管理员校验。
 */
export function GuardedToggle({ checked, disabled, onChange, label = '停用账号', busy = false }) {
  const [armed, setArmed] = useState(false)
  const timer = useRef(null)
  useEffect(() => () => clearTimeout(timer.current), [])
  useEffect(() => {
    if (!armed) return undefined
    clearTimeout(timer.current)
    timer.current = setTimeout(() => setArmed(false), 5000)
    const onKey = event => { if (event.key === 'Escape') setArmed(false) }
    document.addEventListener('keydown', onKey)
    return () => { clearTimeout(timer.current); document.removeEventListener('keydown', onKey) }
  }, [armed])

  if (!checked) {
    return <span className="guarded-state is-disabled">
      <span>已停用</span>
      <button type="button" className="button button-xs button-ghost" disabled={disabled || busy}
        onClick={() => onChange(true)}>重新启用</button>
    </span>
  }
  return <span className={`guarded-toggle ${armed ? 'is-armed' : ''}`}>
    <button type="button" className="switch-guard" aria-pressed={armed}
      aria-label={armed ? '收起停用确认盖' : '先解锁停用操作'}
      disabled={disabled || busy} onClick={() => setArmed(value => !value)}>
      <ShieldAlert size={12} />{armed ? '已解锁' : '保护盖'}
    </button>
    <button type="button" role="switch" aria-checked="true"
      className={`guarded-switch ${armed ? 'is-ready' : ''}`}
      disabled={!armed || disabled || busy}
      title={armed ? label : '请先点开保护盖'}
      onClick={() => { setArmed(false); onChange(false) }}>
      <span />
    </button>
    {armed && <small>再次点击确认停用</small>}
  </span>
}
