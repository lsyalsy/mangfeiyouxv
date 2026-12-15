import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  Plus, Save, Download, Trash2, Route as RouteIcon, MousePointer2,
  Move, LockKeyhole, CornerUpRight, Plane, TriangleAlert, Upload,
} from 'lucide-react'
import { api, useApp, downloadJson } from '../store.jsx'
import {
  PageHeader, Panel, Button, StatusBadge, Notice, Modal, Field, Input,
  Select, EmptyState, KeyValue,
} from '../components/UI.jsx'

const initialPoints = [
  { name: 'WP01', x: 0, y: 0, z: 5, hold_s: 2 },
  { name: 'WP02', x: 20, y: 0, z: 5, hold_s: 2 },
  { name: 'WP03', x: 20, y: 30, z: 5, hold_s: 2 },
  { name: 'WP04', x: 0, y: 30, z: 5, hold_s: 2 },
]

function RouteCanvas({ points, selected, onSelect, onAdd, editable }) {
  const svgRef = useRef(null)
  const [dragIndex, setDragIndex] = useState(null)
  const width = 760
  const height = 470
  const padding = 58
  const bounds = useMemo(() => {
    const xs = points.map(p => Number(p.x) || 0)
    const ys = points.map(p => Number(p.y) || 0)
    const minX = Math.min(-10, ...xs), maxX = Math.max(30, ...xs)
    const minY = Math.min(-10, ...ys), maxY = Math.max(40, ...ys)
    const span = Math.max(maxX - minX, maxY - minY, 40)
    return { minX: (minX + maxX) / 2 - span / 2, maxX: (minX + maxX) / 2 + span / 2, minY: (minY + maxY) / 2 - span / 2, maxY: (minY + maxY) / 2 + span / 2 }
  }, [points])
  const sx = x => padding + (x - bounds.minX) / (bounds.maxX - bounds.minX) * (width - padding * 2)
  const sy = y => height - padding - (y - bounds.minY) / (bounds.maxY - bounds.minY) * (height - padding * 2)
  const inverse = event => {
    const rect = svgRef.current.getBoundingClientRect()
    const px = (event.clientX - rect.left) / rect.width * width
    const py = (event.clientY - rect.top) / rect.height * height
    return {
      x: Math.round((bounds.minX + (px - padding) / (width - padding * 2) * (bounds.maxX - bounds.minX)) * 10) / 10,
      y: Math.round((bounds.minY + (height - padding - py) / (height - padding * 2) * (bounds.maxY - bounds.minY)) * 10) / 10,
    }
  }
  const pointerDown = (event, index) => {
    if (!editable) return
    event.stopPropagation()
    setDragIndex(index)
    onSelect(index)
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  const pointerMove = event => {
    if (dragIndex === null || !editable) return
    const { x, y } = inverse(event)
    onAdd('move', dragIndex, { x, y })
  }
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${sx(p.x)},${sy(p.y)}`).join(' ')
  const gridSize = 5
  return <svg ref={svgRef} className="route-canvas" viewBox={`0 0 ${width} ${height}`} onPointerMove={pointerMove} onPointerUp={() => setDragIndex(null)} onClick={event => {
    if (!editable || event.target.closest('.waypoint-node')) return
    const { x, y } = inverse(event)
    onAdd('add', null, { x, y, z: 5, hold_s: 2 })
  }}>
    <defs><pattern id="route-grid" width="28" height="28" patternUnits="userSpaceOnUse"><path d="M 28 0 L 0 0 0 28" fill="none" stroke="#e7ece7" strokeWidth="1" /></pattern></defs>
    <rect x="0" y="0" width={width} height={height} fill="#f7f9f6" />
    <rect x={padding} y={padding / 2} width={width - padding * 2} height={height - padding} fill="url(#route-grid)" />
    <g className="route-axis"><text x={padding} y={height - 20}>局部 X / m</text><text x={16} y={30}>局部 Y / m</text></g>
    {[0, 0.25, 0.5, 0.75, 1].map(t => <g key={t}>
      <text x={padding + t * (width - padding * 2)} y={height - 35} textAnchor="middle" className="route-tick">{(bounds.minX + t * (bounds.maxX - bounds.minX)).toFixed(0)}</text>
      <text x={padding - 10} y={height - padding - t * (height - padding * 2) + 4} textAnchor="end" className="route-tick">{(bounds.minY + t * (bounds.maxY - bounds.minY)).toFixed(0)}</text>
    </g>)}
    <polygon points={`${sx(2)},${sy(2)} ${sx(24)},${sy(2)} ${sx(24)},${sy(34)} ${sx(2)},${sy(34)}`} fill="#e8f0e4" fillOpacity=".65" stroke="#b7cbb0" strokeDasharray="5 4" />
    <text x={sx(13)} y={sy(18)} textAnchor="middle" className="route-zone-label">局部作业区示意 · 非真实地块边界</text>
    {points.length > 1 && <path d={path} fill="none" stroke="#39785b" strokeWidth="2.5" strokeDasharray="7 5" />}
    {points.map((point, index) => <g key={index} className={`waypoint-node ${selected === index ? 'selected' : ''}`} transform={`translate(${sx(point.x)},${sy(point.y)})`} onPointerDown={e => pointerDown(e, index)} onClick={e => { e.stopPropagation(); onSelect(index) }}>
      {selected === index && <circle r="17" fill="#39785b" opacity=".12" />}
      <circle r="10" fill={index === 0 ? '#2f6f52' : 'white'} stroke="#39785b" strokeWidth="2" />
      <text y="4" textAnchor="middle" fontSize="10" fontWeight="700" fill={index === 0 ? 'white' : '#2f6f52'}>{index + 1}</text>
      <text x="14" y="-12" className="waypoint-label">{point.name || `WP${index + 1}`}</text>
    </g>)}
    <g transform={`translate(${width - 50},48)`}><path d="M0 18 L0 -10 M-5 -4 L0 -12 L5 -4" stroke="#52665a" fill="none" strokeWidth="1.5" /><text x="0" y="-19" textAnchor="middle" fontSize="11" fill="#52665a">N?</text></g>
  </svg>
}

export default function Routes() {
  const { toast, canWrite } = useApp()
  const [routes, setRoutes] = useState([])
  const [selectedRouteId, setSelectedRouteId] = useState('new')
  const [name, setName] = useState('果园巡检航线草稿 01')
  const [points, setPoints] = useState(initialPoints)
  const [selectedPoint, setSelectedPoint] = useState(0)
  const [altitude, setAltitude] = useState(5)
  const [saving, setSaving] = useState(false)
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const isDraft = selectedRouteId === 'new' || selectedRouteId.startsWith('RTE-LOCAL')
  const editable = canWrite && isDraft
  const selectedRoute = routes.find(route => route.id === selectedRouteId)

  useEffect(() => { api('/api/routes').then(result => setRoutes(result.items || [])).catch(e => toast(e.message, 'error')) }, [toast])

  const chooseRoute = id => {
    setSelectedRouteId(id)
    if (id === 'new') {
      setName('果园巡检航线草稿 01')
      setPoints(initialPoints)
      setAltitude(5)
      setSelectedPoint(0)
      return
    }
    const route = routes.find(item => item.id === id)
    if (route) {
      setName(route.name)
      setPoints(route.waypoints || [])
      setAltitude(route.altitude_m || 5)
      setSelectedPoint(0)
    }
  }

  const updatePoint = (action, index, value) => {
    if (!editable) return
    if (action === 'add') {
      setPoints(items => [...items, { name: `WP${String(items.length + 1).padStart(2, '0')}`, ...value }])
      setSelectedPoint(points.length)
    } else if (action === 'move') {
      setPoints(items => items.map((p, i) => i === index ? { ...p, ...value } : p))
    } else if (action === 'update') {
      setPoints(items => items.map((p, i) => i === index ? { ...p, ...value } : p))
    } else if (action === 'delete') {
      if (points.length <= 2) return toast('航线至少保留 2 个航点', 'warning')
      setPoints(items => items.filter((_, i) => i !== index))
      setSelectedPoint(Math.max(0, index - 1))
    }
  }

  const save = async () => {
    if (!canWrite) return toast('只读查看者不能保存航线', 'warning')
    setSaving(true)
    try {
      const result = await api('/api/routes', { method: 'POST', body: { name, altitude_m: altitude, waypoints: points } })
      toast('航线草稿已保存到 MySQL；未进行坐标配准或下发')
      const updated = await api('/api/routes')
      setRoutes(updated.items || [])
      setSelectedRouteId(result.id)
    } catch (error) { toast(error.message, 'error') }
    finally { setSaving(false) }
  }

  const exportRoute = () => {
    downloadJson(`${name || 'route'}.json`, {
      exported_at: new Date().toISOString(), name, frame: 'local_demo_cartesian', altitude_m: altitude,
      notice: '局部演示坐标，未与 UTM、真实 DEM、home 或起飞点配准；不可直接用于飞行。', waypoints: points,
    })
    toast('航线 JSON 已导出，包含不可直接飞行的范围声明')
  }

  const importJson = () => {
    try {
      const parsed = JSON.parse(importText)
      const incoming = Array.isArray(parsed) ? parsed : parsed.waypoints
      if (!Array.isArray(incoming) || incoming.length < 2) throw new Error('需包含至少 2 个航点的 waypoints 数组')
      setPoints(incoming.map((p, i) => ({ name: p.name || `WP${i + 1}`, x: Number(p.x), y: Number(p.y), z: Number(p.z ?? altitude), hold_s: Number(p.hold_s ?? 2) })))
      setImportOpen(false)
      toast('已导入为未保存草稿；请检查坐标系和高度')
    } catch (error) { toast(error.message, 'error') }
  }

  const distance = useMemo(() => points.slice(1).reduce((sum, p, i) => sum + Math.hypot(p.x - points[i].x, p.y - points[i].y), 0), [points])

  return <div className="page">
    <PageHeader eyebrow="ROUTE NETWORK / 航点编辑" title="航路网与航线" description="管理历史验证航线和 MySQL 业务草稿。此版本演示航点编辑，不包含多任务共用航路网优化算法。" actions={<>
      {canWrite && <Button icon={Upload} onClick={() => setImportOpen(true)}>导入 JSON</Button>}
      <Button icon={Download} onClick={exportRoute}>导出</Button>
      {canWrite && <Button variant="primary" icon={Save} loading={saving} onClick={save}>保存草稿</Button>}
    </>} />
    {!canWrite && <Notice tone="info" title="当前为只读查看者">可浏览、选择和导出航线；新建、导入、拖动航点及保存草稿需要编辑成员或管理员权限。</Notice>}
    <Notice tone="warning" title="未完成 UTM → ENU → 起飞点配准，不能用于果园首飞">
      编辑器使用局部笛卡尔坐标，Y 轴北向标记仅为示意。历史 square 航线使用 PX4 local NED 绝对 z，和这里的演示坐标不能直接混用。
    </Notice>

    <div className="route-layout">
      <aside className="route-library">
        <div className="library-header"><span>航线库</span>{canWrite && <Button size="xs" variant="ghost" icon={Plus} onClick={() => chooseRoute('new')}>新建</Button>}</div>
        <button className={`route-library-item ${selectedRouteId === 'new' ? 'active' : ''}`} onClick={() => chooseRoute('new')}>
          <RouteIcon size={17} /><div><strong>未命名编辑区</strong><span>从 4 个示例航点开始</span></div><StatusBadge tone="orange">草稿</StatusBadge>
        </button>
        {routes.map(route => <button key={route.id} className={`route-library-item ${selectedRouteId === route.id ? 'active' : ''}`} onClick={() => chooseRoute(route.id)}>
          <RouteIcon size={17} /><div><strong>{route.name}</strong><span>{route.waypoints?.length || 0} 个航点 · {route.origin === 'HISTORICAL_SITL' ? '历史 SITL' : 'MySQL 保存'}</span></div>
        </button>)}
        <div className="library-summary">
          <KeyValue items={[
            { label: '航点', value: points.length },
            { label: '水平折线长度', value: `${distance.toFixed(1)} m` },
            { label: '高度参考', value: `${altitude} m（待定义）` },
            { label: '调度状态', value: '未下发' },
          ]} />
        </div>
        <div className="library-tip"><MousePointer2 size={15} /><p>{canWrite ? '单击空白处添加航点；拖动编号可调整平面位置。点击航点后可在右侧精确编辑。' : '查看者可选择航线和航点查看参数；编辑操作需要编辑成员或管理员权限。'}</p></div>
      </aside>

      <Panel className="route-editor-panel" flush title={<div className="route-name-editor"><Input value={name} onChange={e => setName(e.target.value)} aria-label="航线名称" disabled={!editable} /></div>} action={<StatusBadge tone={editable ? 'orange' : 'green'}>{!canWrite ? '查看者 · 只读' : isDraft ? '业务草稿 · 不可下发' : '历史证据 · 只读'}</StatusBadge>}>
        <div className="route-canvas-toolbar">
          <span><MousePointer2 size={14} />选择 / 拖动</span>
          <span><Plus size={14} />点击空白添加</span>
          <span><Move size={14} />局部 XY</span>
          <Button size="xs" variant="ghost" icon={LockKeyhole} disabled>航线锁定</Button>
        </div>
        <RouteCanvas points={points} selected={selectedPoint} onSelect={setSelectedPoint} onAdd={updatePoint} editable={editable} />
        <div className="route-statusbar"><span><i className="tiny-dot orange" />LOCAL_DEMO_CARTESIAN</span><span>缩放：适应画布</span><span>{points.length} WP / {distance.toFixed(1)} m</span></div>
      </Panel>

      <aside className="waypoint-editor">
        <div className="library-header"><span>航点属性</span><Button size="xs" variant="ghost" icon={Trash2} disabled={!editable} onClick={() => updatePoint('delete', selectedPoint)}>删除</Button></div>
        {points[selectedPoint] ? <div className="waypoint-form">
          <Field label="航点名称"><Input disabled={!editable} value={points[selectedPoint].name || ''} onChange={e => updatePoint('update', selectedPoint, { name: e.target.value })} /></Field>
          <div className="form-grid three-columns">
            {['x', 'y', 'z'].map(key => <Field key={key} label={`${key.toUpperCase()} / m`}><Input type="number" step="0.1" disabled={!editable} value={points[selectedPoint][key]} onChange={e => updatePoint('update', selectedPoint, { [key]: Number(e.target.value) })} /></Field>)}
          </div>
          <Field label="停留时间 / s"><Input type="number" min="0" max="300" disabled={!editable} value={points[selectedPoint].hold_s ?? 2} onChange={e => updatePoint('update', selectedPoint, { hold_s: Number(e.target.value) })} /></Field>
          {selectedRoute?.frame === 'ned' && <Notice tone="info">历史航线的 z 是 PX4 local NED 绝对坐标；-5.85 不等同于相对起飞点 5 m，需结合 home_z 解释。</Notice>}
        </div> : <EmptyState compact title="请选择航点" />}
        <div className="route-settings">
          <h3>任务参数</h3>
          <Field label="默认相对高度 / m（仅记录）"><Input type="number" value={altitude} disabled={!editable} onChange={e => setAltitude(Number(e.target.value))} /></Field>
          <Field label="任务类型"><Select defaultValue="巡检" disabled={!editable}><option>巡检</option><option>飞防</option><option>运输</option></Select></Field>
          <Button className="full-width" disabled title="需要真实坐标、冲突检测、调度器和飞控网关"><Plane size={15} />下发到仿真 / 实机</Button>
          <p className="field-hint">下发功能尚未接通。保存草稿不会启动 PX4，也不会修改历史 waypoints.json。</p>
        </div>
      </aside>
    </div>

    <Modal open={importOpen} onClose={() => setImportOpen(false)} title="导入航线 JSON" description="支持 waypoints 数组或包含该字段的对象；导入后先检查坐标系" footer={<><Button onClick={() => setImportOpen(false)}>取消</Button><Button variant="primary" onClick={importJson}>导入到编辑区</Button></>}>
      <Field label="航线 JSON"><textarea className="input code-input" rows={14} value={importText} onChange={e => setImportText(e.target.value)} placeholder={'{\n  "waypoints": [\n    {"name":"WP01","x":0,"y":0,"z":-5,"hold_s":2}\n  ]\n}'} /></Field>
    </Modal>
  </div>
}
