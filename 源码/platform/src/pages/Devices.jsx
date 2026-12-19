import React, { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Plus, Search, Plane, Radio, Cpu, Router, MoreHorizontal, Eye,
  Copy, Check, KeyRound, Send, Clock3, ShieldCheck, Terminal, RefreshCw,
} from 'lucide-react'
import { api, useApp, deviceTypeLabels, formatDate } from '../store.jsx'
import {
  PageHeader, Panel, Button, Input, Select, StatusBadge, Drawer, Field,
  Textarea, Notice, KeyValue, EmptyState, Modal,
} from '../components/UI.jsx'

const typeIcons = { drone: Plane, sensor: Radio, edge: Cpu, gateway: Router }

export default function Devices() {
  const { data, refresh, toast, canWrite } = useApp()
  const [params, setParams] = useSearchParams()
  const [query, setQuery] = useState('')
  const [type, setType] = useState('all')
  const [protocol, setProtocol] = useState('all')
  const [selectedId, setSelectedId] = useState(params.get('device') || '')
  const [createOpen, setCreateOpen] = useState(false)
  const [created, setCreated] = useState(null)
  const [deviceToken, setDeviceToken] = useState('')
  const [creating, setCreating] = useState(false)
  const [copied, setCopied] = useState('')
  const [telemetry, setTelemetry] = useState([])
  const [telemetryLoading, setTelemetryLoading] = useState(false)
  const [sending, setSending] = useState(false)
  const [sample, setSample] = useState(JSON.stringify({ temperature: 26.4, humidity: 68.2, wind_speed: 2.1, battery: 92 }, null, 2))
  const [form, setForm] = useState({ name: '', type: 'sensor', model: 'ESP32 环境节点', protocol: 'HTTP', location: 'P01 候选样地（待确认）' })

  const devices = data?.devices || []
  const selected = devices.find(d => d.id === selectedId)
  const filtered = useMemo(() => devices.filter(d => {
    const keyword = query.toLowerCase()
    return (!keyword || `${d.name} ${d.id} ${d.model}`.toLowerCase().includes(keyword))
      && (type === 'all' || d.type === type)
      && (protocol === 'all' || d.protocol === protocol)
  }), [devices, query, type, protocol])

  const loadTelemetry = async id => {
    if (!id) return
    setTelemetryLoading(true)
    try {
      const result = await api(`/api/devices/${encodeURIComponent(id)}/telemetry?limit=30`)
      setTelemetry(result.items || [])
    } catch (error) { toast(error.message, 'error') }
    finally { setTelemetryLoading(false) }
  }

  useEffect(() => {
    if (selectedId && selected?.origin === 'REGISTERED_MYSQL') loadTelemetry(selectedId)
    else setTelemetry([])
  }, [selectedId, selected?.origin])

  const openDevice = id => {
    if (created?.id !== id) setDeviceToken('')
    setSelectedId(id)
    setParams({ device: id }, { replace: true })
  }
  const close = () => {
    setSelectedId('')
    const next = new URLSearchParams(params)
    next.delete('device')
    setParams(next, { replace: true })
  }

  // 浏览器前进/后退或直接打开 ?device=... 时保持表格与详情联动。
  useEffect(() => {
    const fromUrl = params.get('device') || ''
    setSelectedId(previous => previous === fromUrl ? previous : fromUrl)
  }, [params])

  const createDevice = async event => {
    event.preventDefault()
    setCreating(true)
    try {
      const result = await api('/api/devices', { method: 'POST', body: form })
      setCreated(result)
      setDeviceToken(result.token)
      setCreateOpen(false)
      await refresh()
      toast('设备已登记，请保存一次性接入密钥')
    } catch (error) { toast(error.message, 'error') }
    finally { setCreating(false) }
  }

  const copy = async (text, key) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(key)
      toast('已复制到剪贴板')
      setTimeout(() => setCopied(''), 1800)
    } catch { toast('浏览器未允许复制，请手动选择文本', 'warning') }
  }

  const sendSample = async () => {
    let payload
    try { payload = JSON.parse(sample) } catch { toast('遥测内容必须是合法 JSON', 'error'); return }
    setSending(true)
    try {
      await api(`/api/ingest/${selected.id}`, {
        method: 'POST',
        headers: { 'X-Device-Token': deviceToken },
        body: payload,
      })
      toast('上报成功；但重新打开页面后需使用创建时保存的密钥')
      await Promise.all([loadTelemetry(selected.id), refresh()])
    } catch (error) {
      toast(error.message.includes('密钥') ? '请在请求头 X-Device-Token 中填入该设备的有效密钥；密钥仅创建时显示。' : error.message, 'error')
    } finally { setSending(false) }
  }

  return <div className="page">
    <PageHeader eyebrow="DEVICE FABRIC" title="设备管理" description="统一登记无人机、环境传感器、边缘节点与网关。当前在线状态仅反映 HTTP 遥测上报。" actions={<>
      <Button icon={RefreshCw} onClick={() => refresh().then(() => toast('设备列表已刷新')).catch(e => toast(e.message, 'error'))}>刷新</Button>
      {canWrite && <Button variant="primary" icon={Plus} onClick={() => { setCreated(null); setCreateOpen(true) }}>接入新设备</Button>}
    </>} />

    {!canWrite && <Notice tone="info" title="当前为只读查看者">可查看设备档案与遥测；设备登记和测试遥测需要编辑成员或管理员权限。</Notice>}
    <Notice tone="info" title="历史 PX4 实例显示“当前未连接”是正常状态">
      2026-12-11 的三机隔离证据仍然保留；这不代表现在有三个在线 ROS 2 节点。新登记的 MQTT / ROS 2 / MAVLink 设备也只完成档案登记，适配器需另行启动。
    </Notice>

    <div className="summary-tabs">
      {[['all', '全部设备', devices.length], ['drone', '无人机 / PX4', devices.filter(d => d.type === 'drone').length], ['sensor', '环境传感器', devices.filter(d => d.type === 'sensor').length], ['edge', '边缘节点', devices.filter(d => d.type === 'edge').length], ['gateway', '网关', devices.filter(d => d.type === 'gateway').length]].map(([key, label, count]) => <button key={key} className={type === key ? 'active' : ''} onClick={() => setType(key)}>{label}<span>{count}</span></button>)}
    </div>

    <Panel flush>
      <div className="table-toolbar">
        <div className="search-input"><Search size={16} /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索设备名称、编号或型号" /></div>
        <Select value={protocol} onChange={e => setProtocol(e.target.value)} aria-label="协议筛选">
          <option value="all">全部协议</option><option>HTTP</option><option>ROS2</option><option>MQTT</option><option>MAVLink</option>
        </Select>
        <span className="toolbar-count">{filtered.length} 台设备</span>
      </div>
      <div className="table-wrap">
        <table className="data-table device-table">
          <thead><tr><th>设备名称 / 编号</th><th>类型与型号</th><th>接入协议</th><th>状态</th><th>最近上报 / 证据</th><th>位置或命名空间</th><th>操作</th></tr></thead>
          <tbody>
            {filtered.map(device => {
              const Icon = typeIcons[device.type] || Cpu
              const online = device.status === 'HTTP_REPORTED'
              return <tr key={device.id} className="clickable" onClick={() => openDevice(device.id)}>
                <td><div className="device-name-cell"><span className={`device-icon device-${device.type}`}><Icon size={18} /></span><div><strong>{device.name}</strong><span>{device.id}</span></div></div></td>
                <td><strong className="table-primary">{deviceTypeLabels[device.type]}</strong><span className="table-secondary">{device.model}</span></td>
                <td><span className="protocol-tag">{device.protocol}</span>{device.origin === 'REGISTERED_MYSQL' && <span className="table-secondary">MySQL 登记</span>}</td>
                <td><StatusBadge tone={online ? 'green' : device.status === 'NEVER_REPORTED' ? 'orange' : 'neutral'} dot>{device.status_label}</StatusBadge></td>
                <td>{device.last_seen_at ? formatDate(device.last_seen_at) : <span className="muted">无实时上报</span>}<span className="table-secondary">{device.telemetry_count ? `${device.telemetry_count} 条遥测` : device.last_evidence_at ? formatDate(device.last_evidence_at) : '等待首次连接'}</span></td>
                <td><span className="mono small">{device.namespace || device.location || '—'}</span></td>
                <td><Button size="xs" variant="ghost" icon={Eye} onClick={e => { e.stopPropagation(); openDevice(device.id) }}>详情</Button></td>
              </tr>
            })}
          </tbody>
        </table>
        {!filtered.length && <EmptyState title="没有符合条件的设备" description={canWrite ? '调整筛选条件，或接入一台新的 HTTP / MQTT / ROS 2 设备。' : '调整筛选条件；设备登记需要编辑成员或管理员权限。'} action={canWrite && <Button variant="primary" icon={Plus} onClick={() => setCreateOpen(true)}>接入新设备</Button>} />}
      </div>
    </Panel>

    <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="接入新设备" description="先建立设备档案；HTTP JSON 上报可立即联调，其他协议只登记适配器配置。" width={650} footer={<>
      <Button onClick={() => setCreateOpen(false)}>取消</Button>
      <Button variant="primary" form="device-form" type="submit" loading={creating}>创建设备与密钥</Button>
    </>}>
      <form id="device-form" className="form-grid" onSubmit={createDevice}>
        <Field label="设备名称" required className="span-2"><Input required minLength={2} maxLength={40} value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder="例如：1 号环境采集节点" /></Field>
        <Field label="设备类型"><Select value={form.type} onChange={e => {
          const type = e.target.value
          const presets = { sensor: ['ESP32 环境节点', 'MQTT'], edge: ['树莓派 5 边缘节点', 'HTTP'], drone: ['PX4 仿真 / 机载计算机', 'ROS2'], gateway: ['园区接入网关', 'MQTT'] }
          setForm({ ...form, type, model: presets[type][0], protocol: presets[type][1] })
        }}>{Object.entries(deviceTypeLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select></Field>
        <Field label="接入协议"><Select value={form.protocol} onChange={e => setForm({ ...form, protocol: e.target.value })}><option>HTTP</option><option>MQTT</option><option>ROS2</option><option>MAVLink</option></Select></Field>
        <Field label="型号 / 描述"><Input value={form.model} onChange={e => setForm({ ...form, model: e.target.value })} /></Field>
        <Field label="位置 / 命名空间"><Input value={form.location} onChange={e => setForm({ ...form, location: e.target.value })} /></Field>
        {form.protocol !== 'HTTP' && <div className="span-2"><Notice tone="warning">{form.protocol} 适配器尚未在本平台运行。创建后会标记为“适配器未启动”，不会伪造连接成功；真实接入需配置 broker、ROS_DOMAIN_ID 或 MAVLink 端点。</Notice></div>}
      </form>
    </Modal>

    <Modal open={!!created} onClose={() => setCreated(null)} title="设备接入密钥" description={created?.name} width={650} footer={<Button variant="primary" onClick={() => { setCreated(null); openDevice(created.id) }}>保存好了，查看设备</Button>}>
      <Notice tone="warning" title="密钥只显示这一次">服务端只保存 SHA-256 哈希。关闭窗口后无法再次查看，遗失只能重新登记设备。</Notice>
      <Field label="Device ID"><div className="copy-field"><code>{created?.id}</code><button onClick={() => copy(created?.id, 'id')}>{copied === 'id' ? <Check size={15} /> : <Copy size={15} />}</button></div></Field>
      <Field label="Access Token"><div className="copy-field"><code className="token-code">{created?.token}</code><button onClick={() => copy(created?.token, 'token')}>{copied === 'token' ? <Check size={15} /> : <Copy size={15} />}</button></div></Field>
      <Field label="上报地址"><div className="copy-field"><code>POST http://127.0.0.1:8787{created?.ingest_url}</code><button onClick={() => copy(`http://127.0.0.1:8787${created?.ingest_url}`, 'url')}>{copied === 'url' ? <Check size={15} /> : <Copy size={15} />}</button></div></Field>
      <pre className="code-block">{`curl -X POST http://127.0.0.1:8787${created?.ingest_url} ^\n  -H "Content-Type: application/json" ^\n  -H "X-Device-Token: ${created?.token}" ^\n  -d "{\\"temperature\\":26.4,\\"humidity\\":68.2}"`}</pre>
      <p className="field-hint">跨平台 PowerShell / Python 示例见“接入中心”。当前仅允许本机访问。</p>
    </Modal>

    <Drawer open={!!selected} onClose={close} title={selected?.name || '设备详情'} subtitle={selected?.id} width={570} footer={selected?.origin === 'REGISTERED_MYSQL' && (canWrite ? <Button variant="primary" icon={Send} loading={sending} onClick={sendSample}>发送测试遥测</Button> : <span className="field-hint">只读查看者不能发送测试遥测</span>)}>
      {selected && <div className="drawer-sections">
        <div className="detail-status-row">
          <StatusBadge tone={selected.status === 'HTTP_REPORTED' ? 'green' : selected.origin === 'REGISTERED_MYSQL' ? 'orange' : 'neutral'} dot>{selected.status_label}</StatusBadge>
          <span className="mono small">{selected.protocol}</span>
          {selected.origin === 'REGISTERED_MYSQL' && <span className="detail-id">MySQL 登记</span>}
        </div>
        <KeyValue columns={2} items={[
          { label: '设备类型', value: deviceTypeLabels[selected.type] },
          { label: '型号', value: selected.model },
          { label: '位置 / 命名空间', value: selected.location || selected.namespace },
          { label: '系统 ID', value: selected.system_id },
          { label: '最近上报', value: selected.last_seen_at ? formatDate(selected.last_seen_at) : '无' },
          { label: '累计 HTTP 上报', value: selected.origin === 'HISTORICAL_SITL' ? '—（历史证据）' : (selected.telemetry_count ?? 0) },
        ]} />

        {selected.origin === 'HISTORICAL_SITL' ? <>
          <section className="detail-section"><h3>已验证能力</h3><div className="tag-list">{selected.verified?.map(item => <StatusBadge key={item} tone="green">{item}</StatusBadge>)}</div></section>
          <section className="detail-section"><h3>尚未验证</h3><ul className="check-list pending">{selected.not_verified?.map(item => <li key={item}>{item}</li>)}</ul></section>
          <Notice tone="info">当前没有实时 ROS 2 连接。请前往驾驶舱查看已保存的飞行轨迹，或从证据页打开原始结果。</Notice>
        </> : <>
          <section className="detail-section">
            <h3>HTTP JSON 上报</h3>
            <p className="section-description">请求头使用 <code>X-Device-Token</code> 或 <code>Authorization: Bearer &lt;token&gt;</code>。密钥不随详情接口返回。</p>
            {canWrite ? <>
              <Field label="设备 Token（仅保留在当前页面内存，不写入本地存储）"><Input type="password" autoComplete="off" value={deviceToken} onChange={e => setDeviceToken(e.target.value)} placeholder="粘贴创建设备时显示的 mango_… 密钥" /></Field>
              <Field label="测试 JSON（不会模拟真实传感器）"><Textarea rows={6} className="code-input" value={sample} onChange={e => setSample(e.target.value)} /></Field>
              {!deviceToken && <p className="field-hint">未填写密钥时测试会返回 401。若已关闭一次性密钥窗口且未保存，请重新登记一台测试设备。</p>}
            </> : <Notice tone="info">账号为只读角色，设备 Token 输入与测试上报不可用；下方历史遥测仍可查看。</Notice>}
          </section>
          <section className="detail-section">
            <div className="section-heading"><h3>最近遥测</h3><Button size="xs" variant="ghost" icon={RefreshCw} onClick={() => loadTelemetry(selected.id)}>刷新</Button></div>
            {telemetryLoading ? <p className="muted">正在读取…</p> : telemetry.length ? <div className="telemetry-list">{telemetry.slice().reverse().map((item, index) => <details key={`${item.received_at}-${index}`}>
              <summary><Clock3 size={13} /><span>{formatDate(item.received_at)}</span><code>{Object.keys(item.payload).slice(0, 3).map(k => `${k}=${item.payload[k]}`).join(' · ')}</code></summary>
              <pre>{JSON.stringify(item.payload, null, 2)}</pre>
            </details>)}</div> : <EmptyState compact icon={Terminal} title="还没有遥测记录" description="使用创建时保存的密钥发送第一条 JSON 数据。" />}
          </section>
        </>}
      </div>}
    </Drawer>
  </div>
}
