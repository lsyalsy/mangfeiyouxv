import React, { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Cable, Radio, Bot, Plane, Webhook, Copy, Check, Terminal,
  ShieldCheck, ArrowRight, CircleOff, Activity, Database, KeyRound,
} from 'lucide-react'
import { api, useApp } from '../store.jsx'
import { countProtocolDevices, dedupeDevices } from '../integrationCounts.js'
import { PageHeader, Panel, Button, StatusBadge, Notice, Field, Input, Select, KeyValue } from '../components/UI.jsx'

const protocols = [
  { id: 'HTTP', icon: Webhook, title: 'HTTP JSON', subtitle: '环境节点、边缘网关、业务系统上报', status: 'READY', color: 'green', description: '设备登记后使用一次性显示的密钥调用 ingest API；遥测写入 MySQL，并更新最近上报时间。', config: 'POST /api/ingest/{device_id}\nX-Device-Token: <token>\nContent-Type: application/json' },
  { id: 'MQTT', icon: Radio, title: 'MQTT', subtitle: 'ESP32 温湿度 / 风速 / 烟雾等环境量', status: 'NOT_RUNNING', color: 'neutral', description: '本机 broker 与模拟节点按实际运行状态显示；HTTP 上报不会被伪装成 MQTT。TLS、公网暴露和真实设备接入尚未配置。', config: 'mqtt://127.0.0.1:18830\ntopic: mango/sites/P01/devices/+/telemetry\nstatus: adapter_status_from_runtime' },
  { id: 'ROS2', icon: Bot, title: 'ROS 2 / uXRCE-DDS', subtitle: 'PX4 位姿、状态、事件和图像话题', status: 'HISTORICAL', color: 'blue', description: '已有 Jazzy + ros_gz + uXRCE-DDS 与单/三机只读隔离证据。单机实时 SITL 已通过驾驶舱的认证 HTTP/WSL 网关接入；多机控制与 WebSocket/ROS bridge 尚未接入。', config: 'ROS_DOMAIN_ID=0\n/px4_0/fmu/out/vehicle_odometry\n/inspection/uav_pose\nstatus: single_sitl_live_via_http_wsl' },
  { id: 'MAVLink', icon: Plane, title: 'MAVLink', subtitle: 'Pixhawk HITL / 后续真机通道预留', status: 'NOT_RUNNING', color: 'neutral', description: '预留串口/UDP 端点、sysid 与心跳监视。本期不做真机飞行，平台也不发送 Arm、起飞、RTL 或喷施指令。', config: 'udp://127.0.0.1:14550  # 仅示例，未连接\nsysid: 1\nstatus: hitl_and_real_aircraft_not_verified' },
]

export default function Integrations() {
  const { data, toast, canWrite } = useApp()
  const navigate = useNavigate()
  const [selected, setSelected] = useState('HTTP')
  const [copied, setCopied] = useState(false)
  const [config, setConfig] = useState({ broker: '127.0.0.1', port: '18830', prefix: 'mango/sites/P01/devices', domain: '0', endpoint: 'udp://127.0.0.1:14550' })
  const [mqtt, setMqtt] = useState(null)
  const active = protocols.find(p => p.id === selected)
  const mqttProtocol = {
    ...protocols.find(p => p.id === 'MQTT'),
    status: mqtt?.connected ? 'READY' : 'NOT_RUNNING',
    color: mqtt?.connected ? 'green' : 'neutral',
    description: mqtt?.connected
      ? `MQTT 桥接已连接 ${mqtt.broker || '127.0.0.1:18830'}；仅接收已登记模拟设备的遥测，并只读发布 SITL 飞行状态。`
      : 'MQTT 桥接未连接或尚未启动；这里显示最近一次 runtime 状态，不会把 HTTP 上报冒充为 MQTT。',
    config: `mqtt://${mqtt?.broker || '127.0.0.1:18830'}\ntopic: ${mqtt?.subscription || 'mango/sites/P01/devices/+/telemetry'}\nstatus: ${mqtt?.connected ? 'bridge_connected' : 'bridge_disconnected'}`,
  }
  const protocolView = selected === 'MQTT' ? mqttProtocol : active
  const registered = dedupeDevices([...(data?.devices || []), ...(mqtt?.devices || [])])
  useEffect(() => {
    let alive = true
    const load = () => api('/api/live/mqtt').then(result => { if (alive) setMqtt(result) }).catch(() => {})
    load()
    const timer = setInterval(load, 5000)
    return () => { alive = false; clearInterval(timer) }
  }, [])

  const example = `import requests\n\nurl = "http://127.0.0.1:8787/api/ingest/DEV-XXXXXX"\nheaders = {"X-Device-Token": "mango_替换为创建时保存的密钥"}\npayload = {"temperature": 26.4, "humidity": 68.2, "wind_speed": 2.1}\n\nr = requests.post(url, json=payload, headers=headers, timeout=5)\nprint(r.status_code, r.json())`

  const copy = async text => {
    try { await navigator.clipboard.writeText(text); setCopied(true); toast('示例已复制'); setTimeout(() => setCopied(false), 1600) }
    catch { toast('请手动选择代码复制', 'warning') }
  }

  return (<div className="page">
    <PageHeader eyebrow="CONNECTIVITY" title="接入中心" description="把设备、消息总线和仿真通道统一到可追踪的设备档案。协议可用状态以实际运行的适配器为准。" actions={<Button variant="primary" onClick={() => navigate('/devices')}>{canWrite ? '登记 / 查看设备' : '查看设备'}</Button>} />
    <Notice tone="info" title={mqtt?.connected ? 'HTTP 与本机 MQTT 模拟节点均已接入' : 'HTTP 可用；MQTT 以桥接实际状态为准'}>设备密钥仅创建时显示一次，服务端只保存哈希。{canWrite ? '编辑成员和管理员可登记设备。' : '当前为只读查看者，不能登记设备或发送测试上报。'}ROS 2 实时飞行状态已接入驾驶舱；MAVLink 真机/HITL 适配器尚未接入。保存配置不等于连接成功。</Notice>

    <div className="protocol-grid">
      {protocols.map(item => {
        const protocol = item.id === 'MQTT' ? mqttProtocol : item
        return <button key={protocol.id} className={`protocol-card ${selected === protocol.id ? 'active' : ''}`} onClick={() => setSelected(protocol.id)}>
        <div className="protocol-card-top"><span className={`protocol-icon tone-${protocol.color}`}><protocol.icon size={21} /></span><StatusBadge tone={protocol.status === 'READY' ? 'green' : protocol.status === 'HISTORICAL' ? 'blue' : 'neutral'} dot>{protocol.status === 'READY' ? (protocol.id === 'MQTT' ? '桥接已连接' : '本机可用') : protocol.status === 'HISTORICAL' ? '有历史验证' : '未运行'}</StatusBadge></div>
        <h2>{protocol.title}</h2><p>{protocol.subtitle}</p>
        <div className="protocol-card-foot"><span>{countProtocolDevices(registered, protocol.id)} 个登记实例</span><ArrowRight size={15} /></div>
      </button>
      })}
    </div>

    <div className="integration-detail-grid">
      <Panel title={`${protocolView.title} 接入说明`} subtitle={protocolView.description}>
        <pre className="code-block integration-config">{protocolView.config}</pre>
        {selected === 'HTTP' && <div className="http-steps">
          <div><span>1</span><p>{canWrite ? '在“设备管理”中选择“接入新设备”，类型可选传感器、边缘节点或网关，协议保持 HTTP。' : '设备登记由编辑成员或管理员完成；查看者可直接在设备详情中阅读已有上报。'}</p></div>
          <div><span>2</span><p>保存一次性 Token，将 Device ID 替换到 URL。每次请求使用 JSON 对象，字段名可扩展。</p></div>
          <div><span>3</span><p>返回设备详情查看最近 30 条上报。遥测保存在 MySQL；示例默认访问本机回环地址，不代表已接入公网。</p></div>
        </div>}
        {selected === 'MQTT' && <div className="form-grid integration-form">
          <Field label="Broker 地址"><Input value={mqtt?.broker?.split(':')[0] || config.broker} readOnly /></Field>
          <Field label="端口"><Input value={mqtt?.broker?.split(':')[1] || config.port} readOnly /></Field>
          <Field label="订阅主题" className="span-2"><Input value={mqtt?.subscription || 'mango/sites/P01/devices/+/telemetry'} readOnly /></Field>
          <div className="span-2"><StatusBadge tone={mqtt?.connected ? 'green' : 'neutral'} dot>{mqtt?.connected ? '桥接已连接' : '桥接未连接'}</StatusBadge><span className="field-hint">接受 {mqtt?.accepted ?? 0} · 拒绝 {mqtt?.rejected ?? 0} · 去重 {mqtt?.duplicates ?? 0} · {mqtt?.storage || 'LOCAL_JSONL'}{mqtt?.mysql_sync_enabled ? ` · MySQL 已补写 ${mqtt?.mysql_synced ?? 0} / pending ${mqtt?.mysql_pending ?? 0}` : ''}</span></div>
          {mqtt?.mysql_last_error && <div className="span-2"><Notice tone="warning" title="MySQL 同步待重试">本地 JSONL 未丢失；outbox 会按原设备 ID 和 message_id 重试。{mqtt.mysql_last_error}</Notice></div>}
          <div className="span-2"><code className="block-code">python scripts/live/start_mqtt_broker.py{'\n'}python platform/mqtt_bridge.py{'\n'}python scripts/live/mqtt_sim_node.py --count 20</code><p className="field-hint">模拟数据明确标记 SIMULATED_NODE；默认写本地 JSONL。MANGO_MYSQL_SYNC=1 后按稳定设备 ID 匹配 MySQL device.id，并通过 outbox 重试；显示名称相同不会自动绑定。飞行状态主题 mango/sites/P01/flight/status 只读，不接受 MQTT 飞行命令。</p></div>
        </div>}
        {selected === 'ROS2' && <KeyValue items={[
          { label: '已验证环境', value: 'Ubuntu 24.04 / ROS 2 Jazzy / PX4 v1.15.2' },
          { label: '桥接', value: 'ros_gz_bridge + uXRCE-DDS Agent 2.4.2' },
          { label: '历史话题', value: '/fmu/out/vehicle_odometry、vehicle_status、/clock' },
          { label: '网页实时通道', value: '已通过本机认证 HTTP/WSL 网关接入驾驶舱，无需 rosbridge' },
          { label: '多机', value: '仅通过 /px4_0..2 命名空间与只读隔离，未验证协同' },
        ]} />}
        {selected === 'MAVLink' && <Notice tone="warning">Pixhawk HITL、基础传感器与真实飞机均未完成。后续接入需单独验证心跳、坐标系、解锁/返航安全逻辑、权限控制与审计，不能直接把网页按钮映射到飞控。</Notice>}
      </Panel>

      <Panel title="Python 上报示例" subtitle="使用项目 trae_env 或安装 requests 的 Python 环境" action={<Button size="sm" variant="ghost" icon={copied ? Check : Copy} onClick={() => copy(example)}>{copied ? '已复制' : '复制'}</Button>}>
        <pre className="code-block python-code">{example}</pre>
        <div className="security-note"><ShieldCheck size={17} /><div><strong>登录后的安全与部署边界</strong><p>已提供会话登录、角色权限、CSRF 校验和操作审计，但不是多租户隔离。服务默认仅监听 127.0.0.1；HTTPS、公网防护、备份恢复和完整密钥轮换仍需部署时另行落实。</p></div></div>
      </Panel>
    </div>

    <Panel title="消息与数据标准化" subtitle="建议后续将不同协议归一到同一设备、遥测、事件和任务模型" flush>
      <div className="pipeline-row">
        <div><Cable size={19} /><strong>协议适配</strong><span>HTTP / MQTT / ROS 2 / MAVLink</span></div><ArrowRight size={17} />
        <div><KeyRound size={19} /><strong>设备认证</strong><span>Device ID + Token / 命名空间</span></div><ArrowRight size={17} />
        <div><Database size={19} /><strong>统一模型</strong><span>设备、遥测、事件、任务、证据</span></div><ArrowRight size={17} />
        <div><Activity size={19} /><strong>规则与存储</strong><span>阈值、告警、MySQL 中心库与历史证据只读</span></div>
      </div>
    </Panel>
  </div>
)
}
