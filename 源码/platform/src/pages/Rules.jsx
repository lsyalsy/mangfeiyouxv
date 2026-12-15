import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  GitBranch, Play, Save, Plus, ChevronRight, ShieldAlert,
  Bug, Flame, HelpCircle, ArrowRight, LockKeyhole, CheckCircle2,
  SlidersHorizontal, Webhook, Database, BellRing,
} from 'lucide-react'
import { useApp } from '../store.jsx'
import { PageHeader, Panel, Button, StatusBadge, Notice, Select, Field, Input, Modal } from '../components/UI.jsx'

const defaultNodes = [
  { id: 'input', type: 'input', title: '事件库 / 手动注入', detail: 'event.category · severity · truth · disposal', icon: Database },
  { id: 'filter', type: 'filter', title: '有效性与坐标检查', detail: '字段枚举、严重度 1–5；空间配准另行校验', icon: SlidersHorizontal },
  { id: 'policy', type: 'policy', title: '处置策略', detail: 'suspected_spray15 / v1_recheck', icon: GitBranch },
  { id: 'action', type: 'action', title: '处方与人工复核', detail: 'SPRAY_UP / STOP / RECHECK + dose_factor', icon: ShieldAlert },
  { id: 'audit', type: 'audit', title: '记录与证据', detail: '只读事件库 + 独立复核记录 + 导出', icon: BellRing },
]

const prescriptions = [
  ['UNKNOWN', '任意', '任意', 'RECHECK', 'None', '人工复核，不自动喷施'],
  ['SUSPECTED', '任意', '任意', 'SPRAY_UP（新）', '1.15', '旧 v1_recheck 策略仍为 RECHECK / None'],
  ['CONFIRMED', '1–4', 'REAL/DECOY 按现有函数', 'SPRAY_UP', '1.40', '实际识别与真值字段不可混为一谈'],
  ['CONFIRMED', '5', 'REAL', 'STOP', '0.0', '严重真实事件停喷；0 不表示复检'],
]

export default function Rules() {
  const { toast } = useApp()
  const navigate = useNavigate()
  const [policy, setPolicy] = useState('suspected_spray15')
  const [nodes, setNodes] = useState(defaultNodes)
  const [addOpen, setAddOpen] = useState(false)
  const [selectedNode, setSelectedNode] = useState('policy')

  return (<div className="page">
    <PageHeader eyebrow="RULE ENGINE" title="规则链" description="将事件处置、阈值告警和数据转发组织为可追踪流程。当前只执行处方映射试算，不自动控制设备。" actions={<>
      <Button icon={Plus} onClick={() => setAddOpen(true)}>添加节点</Button>
      <Button icon={Save} onClick={() => toast('当前规则链为只读示例；策略选择可在事件页试算', 'warning')}>保存版本</Button>
      <Button variant="primary" icon={Play} onClick={() => navigate('/events')}>运行处方试算</Button>
    </>} />
    <Notice tone="warning" title="规则“可计算”不等于“已下发执行”">现有 Python 映射可准确返回动作和剂量因子，但没有连接喷施执行器，也不会生成已喷施记录。环境阈值、MQTT 触发和 Webhook 告警为预留节点。</Notice>

    <div className="rule-layout">
      <Panel className="rule-canvas-panel" title="事件到处方 · v1 / 新策略并存" subtitle="节点顺序依据源码 events/prescription.py 与事件库只读约束整理" action={<StatusBadge tone="blue">只读流程图</StatusBadge>}>
        <div className="rule-canvas">
          {nodes.map((node, index) => <React.Fragment key={node.id}>
            <button className={`rule-node node-${node.type} ${selectedNode === node.id ? 'selected' : ''}`} onClick={() => setSelectedNode(node.id)}>
              <span className="rule-node-icon"><node.icon size={19} /></span>
              <div><strong>{node.title}</strong><small>{node.detail}</small></div>
              <ChevronRight size={15} />
            </button>
            {index < nodes.length - 1 && <div className="rule-connector"><span /><ArrowRight size={16} /></div>}
          </React.Fragment>)}
        </div>
      </Panel>

      <aside className="rule-inspector">
        <Panel title="节点配置" subtitle={selectedNode === 'policy' ? '处置策略' : '节点详情'}>
          {selectedNode === 'policy' ? <>
            <Field label="默认策略版本"><Select value={policy} onChange={e => setPolicy(e.target.value)}><option value="suspected_spray15">suspected_spray15</option><option value="v1_recheck">v1_recheck</option></Select></Field>
            <div className="policy-explain">
              <strong>{policy === 'suspected_spray15' ? '疑似轻度 +15%' : '旧版疑似 → 复检'}</strong>
              <p>{policy === 'suspected_spray15' ? 'SUSPECTED → SPRAY_UP / 1.15；UNKNOWN → RECHECK / None；CONFIRMED 普通 → 1.40；严重 REAL → STOP / 0。' : '仅用于重放旧 v1 归档：SUSPECTED → RECHECK / None。不得用新策略原地改写旧事件或哈希。'}</p>
            </div>
            <Button className="full-width" onClick={() => navigate('/events')}>到事件页验证<ArrowRight size={14} /></Button>
          </> : <div className="node-placeholder"><SlidersHorizontal size={23} /><h3>节点参数只读</h3><p>此版本提供规则链结构展示和真实处方函数试算；拖拽编排、版本发布、断点调试与执行日志尚未实现。</p></div>}
        </Panel>
        <Panel title="执行边界">
          <div className="boundary-list">
            <div><CheckCircle2 size={16} /><span>字段与严重度校验</span><StatusBadge tone="green">已有</StatusBadge></div>
            <div><CheckCircle2 size={16} /><span>剂量因子纯函数</span><StatusBadge tone="green">已有</StatusBadge></div>
            <div><LockKeyhole size={16} /><span>自动喷施 / 复飞</span><StatusBadge tone="neutral">未连接</StatusBadge></div>
            <div><LockKeyhole size={16} /><span>消息触发与通知</span><StatusBadge tone="neutral">预留</StatusBadge></div>
          </div>
        </Panel>
      </aside>
    </div>

    <Panel title="现有处置规则表" subtitle="dose_factor=None 与 0.0 含义不同；前者不自动喷施，后者为停喷" flush>
      <div className="table-wrap"><table className="data-table"><thead><tr><th>disposal</th><th>severity</th><th>truth / 条件</th><th>动作</th><th>剂量因子</th><th>解释</th></tr></thead><tbody>
        {prescriptions.map(row => <tr key={`${row[0]}-${row[1]}`}>{row.map((cell, i) => <td key={i}>{i === 3 ? <StatusBadge tone={cell === 'STOP' ? 'red' : cell === 'RECHECK' ? 'blue' : 'orange'}>{cell}</StatusBadge> : i === 4 ? <code>{cell}</code> : cell}</td>)}</tr>)}
      </tbody></table></div>
    </Panel>

    <div className="rule-template-grid">
      {[
        { icon: Flame, title: '火点 / 烟雾即时通道', desc: '目标 ≤2 s 响应；当前只有注入事件，没有真实烟雾检测或急停联动。', tone: 'red' },
        { icon: Bug, title: '虫害 / 病害异步复核', desc: '落地批处理目标 ≤10 min；需真实图库、检测模型与 OOD 评测。', tone: 'orange' },
        { icon: Webhook, title: '环境阈值转发', desc: '预留温度、湿度、风速规则；MQTT 数据接入后才可配置实际阈值。', tone: 'blue' },
      ].map(item => <Panel key={item.title}><span className={`template-icon tone-${item.tone}`}><item.icon size={20} /></span><h3>{item.title}</h3><p>{item.desc}</p><Button size="sm" disabled>使用模板（待执行器）</Button></Panel>)}
    </div>

    <Modal open={addOpen} onClose={() => setAddOpen(false)} title="添加规则节点" description="第一版仅展示可用节点类型，不会伪造拖拽或发布能力" footer={<Button variant="primary" onClick={() => { setAddOpen(false); toast('节点编辑器尚未开放；现有流程保持不变', 'warning') }}>知道了</Button>}>
      <div className="node-types">{[['阈值判断', '按温度、风速、严重度等字段分支'], ['Webhook 通知', '向外部系统发送复核通知；尚未配置'], ['MQTT 发布', '需先启动 MQTT 适配器'], ['延时 / 批处理', '用于异步识别与报告；尚未实现']].map(([title, desc]) => <button key={title} disabled><Plus size={16} /><div><strong>{title}</strong><span>{desc}</span></div><LockKeyhole size={15} /></button>)}</div>
    </Modal>
  </div>
)
}
