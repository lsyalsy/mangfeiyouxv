import React, { useEffect, useMemo, useState } from 'react'
import { useSearchParams, useNavigate } from 'react-router-dom'
import { Plus, Search, CalendarClock, Plane, ClipboardList, Download, Eye, Ban, CheckCircle2 } from 'lucide-react'
import { api, useApp, downloadCsv, formatDate } from '../store.jsx'
import { PageHeader, Panel, Button, Input, Select, Field, Modal, Textarea, StatusBadge, Drawer, KeyValue, Notice, EmptyState } from '../components/UI.jsx'

export default function Missions() {
  const { data, refresh, toast, canWrite } = useApp()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [type, setType] = useState('all')
  const [status, setStatus] = useState('all')
  const [createOpen, setCreateOpen] = useState(canWrite && params.get('new') === '1')
  const [selectedId, setSelectedId] = useState('')
  const [saving, setSaving] = useState(false)
  const [routes, setRoutes] = useState([])
  const [form, setForm] = useState({ name: '', type: '巡检', device_id: 'UNASSIGNED', route_id: 'UNASSIGNED', scheduled_at: '', notes: '' })
  const missions = data?.missions || []
  const selected = missions.find(m => m.id === selectedId)

  useEffect(() => { api('/api/routes').then(result => setRoutes(result.items || [])).catch(() => {}) }, [])
  useEffect(() => { if (params.get('new') === '1' && canWrite) setCreateOpen(true) }, [params, canWrite])

  const filtered = useMemo(() => missions.filter(m => {
    const keyword = query.toLowerCase()
    return (!keyword || `${m.name} ${m.id}`.toLowerCase().includes(keyword))
      && (type === 'all' || m.type === type)
      && (status === 'all' || m.status === status)
  }), [missions, query, type, status])

  const closeCreate = () => {
    setCreateOpen(false)
    if (params.get('new')) setParams({}, { replace: true })
  }

  const create = async event => {
    event.preventDefault()
    if (!canWrite) return
    setSaving(true)
    try {
      const result = await api('/api/missions', { method: 'POST', body: form })
      await refresh()
      closeCreate()
      setSelectedId(result.id)
      setForm({ name: '', type: '巡检', device_id: 'UNASSIGNED', route_id: 'UNASSIGNED', scheduled_at: '', notes: '' })
      toast('任务草稿已保存到 MySQL；未向任何设备下发')
    } catch (error) { toast(error.message, 'error') }
    finally { setSaving(false) }
  }

  const exportMissions = () => {
    downloadCsv(`mango-missions-${new Date().toISOString().slice(0, 10)}.csv`, filtered.map(m => ({
      任务编号: m.id, 名称: m.name, 类型: m.type, 设备: m.device_id, 状态: m.status_label,
      计划时间: m.scheduled_at || '', 创建时间: m.created_at, 数据范围: m.notice || m.evidence_scope || '',
    })))
    toast('当前筛选结果已导出为 CSV')
  }

  return <div className="page">
    <PageHeader eyebrow="MISSION CENTER" title="任务中心" description="管理巡检、飞防、运输任务草稿与历史飞行记录。当前没有任务调度器或在线执行器。" actions={<>
      <Button icon={Download} onClick={exportMissions}>导出清单</Button>
      {canWrite && <Button variant="primary" icon={Plus} onClick={() => setCreateOpen(true)}>新建任务</Button>}
    </>} />
    <Notice tone="info" title={canWrite ? '“新建任务”只保存 MySQL 业务草稿' : '当前为只读查看者'}>{canWrite ? '不会自动起飞、不会修改 PX4 任务队列，也不会产生“执行中”的假进度。历史 square 记录可进入驾驶舱回放。' : '可查看任务与历史飞行证据；创建任务需要编辑成员或管理员权限，任务下发仍未接入。'}</Notice>

    <div className="metric-strip compact-metrics">
      <div className="metric-item"><div className="metric-label"><CheckCircle2 size={15} />历史完成架次</div><div className="metric-value">1<span>个有完整证据</span></div></div>
      <div className="metric-item"><div className="metric-label"><ClipboardList size={15} />业务草稿</div><div className="metric-value">{missions.filter(m => m.status === 'DRAFT_LOCAL').length}<span>个</span></div></div>
      <div className="metric-item"><div className="metric-label"><CalendarClock size={15} />计划任务</div><div className="metric-value">0<span>已接入调度</span></div></div>
      <div className="metric-item"><div className="metric-label"><Plane size={15} />执行中</div><div className="metric-value">0<span>实时连接</span></div></div>
    </div>

    <Panel flush>
      <div className="table-toolbar">
        <div className="search-input"><Search size={16} /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索任务名称或编号" /></div>
        <Select value={type} onChange={e => setType(e.target.value)} aria-label="任务类型"><option value="all">全部类型</option><option>巡检</option><option>飞防</option><option>运输</option><option>基础飞行验证</option></Select>
        <Select value={status} onChange={e => setStatus(e.target.value)} aria-label="任务状态"><option value="all">全部状态</option><option value="COMPLETED">历史完成</option><option value="DRAFT_LOCAL">业务草稿</option></Select>
      </div>
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr><th>任务名称 / 编号</th><th>类型</th><th>设备</th><th>计划 / 创建时间</th><th>状态</th><th>结果与范围</th><th>操作</th></tr></thead>
          <tbody>{filtered.map(mission => <tr key={mission.id} className="clickable" onClick={() => setSelectedId(mission.id)}>
            <td><strong className="table-primary">{mission.name}</strong><span className="table-secondary mono">{mission.id}</span></td>
            <td>{mission.type}</td><td><span className="mono small">{mission.device_id}</span></td>
            <td>{mission.scheduled_at ? formatDate(mission.scheduled_at) : formatDate(mission.created_at)}<span className="table-secondary">{mission.scheduled_at ? '计划时间（仅记录）' : '创建时间'}</span></td>
            <td><StatusBadge tone={mission.status === 'COMPLETED' ? 'green' : 'orange'} dot>{mission.status_label}</StatusBadge></td>
            <td><span className="scope-text">{mission.notice || mission.evidence_scope}</span></td>
            <td><Button size="xs" variant="ghost" icon={Eye} onClick={e => { e.stopPropagation(); setSelectedId(mission.id) }}>详情</Button></td>
          </tr>)}</tbody>
        </table>
        {!filtered.length && <EmptyState title="暂无任务" description={canWrite ? '新建一个 MySQL 任务草稿，或调整筛选条件。' : '调整筛选条件；创建任务需要编辑成员或管理员权限。'} action={canWrite && <Button variant="primary" onClick={() => setCreateOpen(true)}>新建任务</Button>} />}
      </div>
    </Panel>

    <Modal open={createOpen} onClose={closeCreate} title="新建任务草稿" description="保存任务计划与备注；不进行参数校验之外的航线冲突检测，也不下发设备" width={680} footer={<><Button onClick={closeCreate}>取消</Button><Button variant="primary" form="mission-form" type="submit" loading={saving}>保存草稿</Button></>}>
      <form id="mission-form" className="form-grid" onSubmit={create}>
        <Field label="任务名称" required className="span-2"><Input required minLength={2} maxLength={60} value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="例如：P01 东侧区块巡检演示" /></Field>
        <Field label="任务类型"><Select value={form.type} onChange={e => setForm({ ...form, type: e.target.value })}><option>巡检</option><option>飞防</option><option>运输</option></Select></Field>
        <Field label="计划时间（可选）"><Input type="datetime-local" value={form.scheduled_at} onChange={e => setForm({ ...form, scheduled_at: e.target.value })} /></Field>
        <Field label="目标设备"><Select value={form.device_id} onChange={e => setForm({ ...form, device_id: e.target.value })}><option value="UNASSIGNED">暂不分配</option>{data?.devices?.filter(d => d.type === 'drone').map(d => <option key={d.id} value={d.id}>{d.name}（当前未连接）</option>)}</Select></Field>
        <Field label="航线"><Select value={form.route_id} onChange={e => setForm({ ...form, route_id: e.target.value })}><option value="UNASSIGNED">暂不选择</option>{routes.map(route => <option key={route.id} value={route.id}>{route.name}</option>)}</Select></Field>
        <Field label="任务备注" className="span-2"><Textarea rows={4} value={form.notes} onChange={e => setForm({ ...form, notes: e.target.value })} placeholder="记录任务目标、观察项或演示说明；不要填写真实敏感坐标。" /></Field>
        <div className="span-2"><Notice tone="warning">所选设备与航线仅建立草稿关联。当前未完成真实地块坐标配准，也未接入任务下发、空域冲突检查与多机调度。</Notice></div>
      </form>
    </Modal>

    <Drawer open={!!selected} onClose={() => setSelectedId('')} title={selected?.name} subtitle={selected?.id} width={540} footer={selected?.origin === 'REAL_PX4_SITL' ? <Button variant="primary" onClick={() => navigate('/cockpit')}>进入历史飞行回放</Button> : <Button disabled icon={Ban}>未接入下发通道</Button>}>
      {selected && <div className="drawer-sections">
        <StatusBadge tone={selected.status === 'COMPLETED' ? 'green' : 'orange'} dot>{selected.status_label}</StatusBadge>
        <KeyValue columns={2} items={[
          { label: '任务类型', value: selected.type }, { label: '设备', value: selected.device_id },
          { label: '航线', value: selected.route_name || selected.route_id },
          { label: '持续时间', value: selected.duration_s ? `${selected.duration_s} s` : '未执行' },
          { label: '创建时间', value: formatDate(selected.created_at) },
          { label: '创建者', value: selected.created_by ? `用户 #${selected.created_by}` : '历史/迁移记录' },
          { label: '计划时间', value: selected.scheduled_at ? formatDate(selected.scheduled_at) : '未设置' },
        ]} />
        <section className="detail-section"><h3>结果与数据范围</h3><Notice tone={selected.origin === 'REAL_PX4_SITL' ? 'info' : 'warning'}>{selected.notice}</Notice></section>
        {selected.evidence_run && <section className="detail-section"><h3>证据目录</h3><code className="block-code">源码/results/sitl_runs/{selected.evidence_run}/</code><p className="section-description">包含 flight_summary.json、flight.ulg、offboard_node.log、waypoints.json 与话题文本。</p></section>}
        {selected.notes && <section className="detail-section"><h3>备注</h3><p>{selected.notes}</p></section>}
      </div>}
    </Drawer>
  </div>
}
