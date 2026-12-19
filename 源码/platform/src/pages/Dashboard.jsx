import React, { useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowRight, ArrowUpRight, CalendarPlus, CheckCircle2, CircleDot,
  ClipboardCheck, Database, Download, FileCheck2, Plane, RadioTower,
  Route, ShieldCheck, TriangleAlert, Workflow,
} from 'lucide-react'
import { useApp, formatNumber, downloadJson, categoryLabels } from '../store.jsx'
import { PageHeader, Panel, Button, StatusBadge, Notice, EmptyState } from '../components/UI.jsx'
import OrchardScene from '../components/OrchardScene.jsx'
import { BarChart, DonutChart, LineChart } from '../components/Charts.jsx'

const categoryColors = { PEST: '#d88445', DISEASE: '#c3a24b', GROWTH: '#76a87b', FOREIGN: '#7b96ad', FIRE: '#c96052' }

export default function Dashboard() {
  const { data, toast, canWrite, runtimeMode, runtimeModes } = useApp()
  const navigate = useNavigate()
  const computeNode = runtimeModes?.compute_node
  const realtimeDegraded = runtimeMode === 'realtime_simulation' && computeNode && !computeNode.reachable
  const manifest = data?.manifest || {}
  const totals = manifest.totals || {}
  const devices = data?.devices || []
  const registered = devices.filter(d => d.origin === 'REGISTERED_MYSQL')
  const historicalDrones = devices.filter(d => d.type === 'drone' && d.origin === 'HISTORICAL_SITL')
  const onlineDevices = devices.filter(d => d.status === 'HTTP_REPORTED')
  const project = data?.project || {}
  const benchmarks = data?.benchmark || []
  const benchmarkMeta = data?.benchmark_meta || {}
  const database = data?.database || {}
  const dbCounts = database.counts || {}
  const dbEventCount = dbCounts.event
  const dbTreeCount = dbCounts.tree
  const plot = (database.plots || [])[0]
  const benchmarkReady = benchmarks.length > 0
  const benchmarkPass = benchmarkReady && benchmarks.every(row => row.status === 'PASS')
  const flight = data?.midterm?.runtime_evidence?.flight
  const reviews = data?.review_count || 0
  const evidenceSummary = data?.evidence_summary || {}
  const unitTestCount = evidenceSummary.unit_tests?.count
  const mqttConnected = data?.mqtt?.connected === true
  const decoyPercent = Number(totals.events) > 0
    ? (Number(totals.truth_counts?.DECOY || 0) / Number(totals.events) * 100).toFixed(1)
    : null

  const eventData = useMemo(() => Object.entries(totals.category_counts || {}).map(([key, value]) => ({
    label: categoryLabels[key] || key, value, color: categoryColors[key],
  })), [totals])

  const exportSummary = () => {
    downloadJson(`mango-dashboard-${new Date().toISOString().slice(0, 10)}.json`, {
      exported_at: new Date().toISOString(),
      scope: 'MySQL 业务汇总；历史证据文件与登记数据分开标记',
      project: data?.project,
      manifest,
      benchmark: benchmarks,
      flight,
      registered_devices: registered,
    })
    toast('总览摘要已导出，未修改原始证据')
  }

  return <div className="page dashboard-page">
    <PageHeader
      eyebrow="ORCHARD OPERATIONS / 多用户工作台"
      title="果园运行总览"
      description="汇聚场景、设备、事件与仿真证据。当前页面不代表实时果园在线状态。"
      actions={<>
        <Button icon={Download} onClick={exportSummary}>导出摘要</Button>
        {canWrite && <Button variant="primary" icon={CalendarPlus} onClick={() => navigate('/missions?new=1')}>新建任务</Button>}
      </>}
    />

    <Notice tone="warning" title="候选公开 DEM 尚未确认真实样地，旧事件坐标也未与新地形配准">
      可演示场景加载、历史飞行与事件处置；暂不可把事件点直接生成果园航线。
      <button className="text-button" onClick={() => navigate('/evidence')}>查看证据边界<ArrowRight size={13} /></button>
    </Notice>

    {realtimeDegraded && <Notice tone="error" title="计算节点不可达，实时仿真已降级">
      {computeNode.notice} 当前页面展示已归档证据与离线实验结果；不显示伪造遥测，也不把历史/离线数据标成实时。
    </Notice>}

    <div className="metric-strip">
      <div className="metric-item">
        <div className="metric-label"><Database size={15} />事件库 v1</div>
        <div className="metric-value">{formatNumber(totals.events)}<span>条 / {manifest.group_count ?? '—'} 组</span></div>
        <div className="metric-foot"><span className="tiny-dot green" />固定种子与 SHA-256 清单{dbEventCount !== undefined ? ` · MySQL ${formatNumber(dbEventCount)} 条${dbEventCount === totals.events ? '一致' : '待核对'}` : ''}</div>
      </div>
      <div className="metric-item">
        <div className="metric-label"><Plane size={15} />仿真飞行器</div>
        <div className="metric-value">{historicalDrones.length}<span>个历史实例</span></div>
        <div className="metric-foot"><span className="tiny-dot gray" />{onlineDevices.length ? `${onlineDevices.length} 台有 HTTP 上报` : '当前均未连接'}</div>
      </div>
      <div className="metric-item">
        <div className="metric-label"><RadioTower size={15} />MySQL 登记设备</div>
        <div className="metric-value">{registered.length}<span>台</span></div>
        <div className="metric-foot"><span className="tiny-dot blue" />HTTP 上报可用，其他适配器待接入</div>
      </div>
      <div className="metric-item">
        <div className="metric-label"><FileCheck2 size={15} />离线验收</div>
        <div className="metric-value">{formatNumber(unitTestCount)}<span>项单元测试通过</span></div>
        <div className="metric-foot"><CheckCircle2 size={13} className="text-green" />midterm 历史报告{evidenceSummary.unit_tests?.generated_at ? ` · ${evidenceSummary.unit_tests.generated_at.slice(0, 10)}` : ''}</div>
      </div>
      <div className="metric-item">
        <div className="metric-label"><ClipboardCheck size={15} />事件复核</div>
        <div className="metric-value">{reviews}<span>条平台记录</span></div>
        <div className="metric-foot">原事件库保持只读，复核单独保存</div>
      </div>
    </div>

    <div className="dashboard-primary-grid">
      <Panel
        className="scene-panel"
        title="果园数字孪生"
        subtitle="预览图由现有三维场景云端重渲染；MySQL 株级属性表与展示模型分开管理"
        action={<Button size="sm" variant="ghost" onClick={() => navigate('/orchard')}>进入果园<ArrowUpRight size={14} /></Button>}
        flush
      >
        <OrchardScene compact />
        <div className="scene-bottom-bar">
          <div><span>设计规模</span><strong>约 {project.design_area_mu ?? '—'} 亩 / {formatNumber(project.design_tree_count)} 株</strong></div>
          <div><span>MySQL 株级入库</span><strong>{dbTreeCount !== undefined ? `${formatNumber(dbTreeCount)} 株${plot?.plot_id ? ` · ${plot.plot_id}` : ''}` : '未导入'}</strong></div>
          <div><span>坐标状态</span><StatusBadge tone="orange">未配准</StatusBadge></div>
          <Button size="sm" onClick={() => navigate('/cockpit')}>查看飞行回放</Button>
        </div>
      </Panel>

      <Panel title="设备与通道" subtitle="历史验证和当前连接分开显示" className="device-overview">
        <div className="connection-summary">
          <div className="connection-ring">
            <strong>{onlineDevices.length}</strong><span>实时在线</span>
          </div>
          <div className="connection-states">
            <div><span><i className="tiny-dot gray" />PX4 历史实例</span><strong>{historicalDrones.length}</strong></div>
            <div><span><i className="tiny-dot blue" />已登记 MySQL 设备</span><strong>{registered.length}</strong></div>
            <div><span><i className="tiny-dot green" />平台业务 API</span><strong>正常</strong></div>
          </div>
        </div>
        <div className="channel-list">
          {[
            ['HTTP JSON', '设备遥测接入', true, '/integrations'],
            ['ROS 2 / DDS', 'PX4 位姿与状态桥接', false, '/integrations'],
            ['MQTT', 'ESP32 环境量上报', mqttConnected, '/integrations'],
            ['MAVLink', '真机 / HITL 预留', false, '/integrations'],
          ].map(([name, desc, ready, to]) => <button key={name} className="channel-row" onClick={() => navigate(to)}>
            <span className={`channel-icon ${ready ? 'ready' : ''}`}><Workflow size={16} /></span>
            <span><strong>{name}</strong><small>{desc}</small></span>
            <StatusBadge tone={ready ? 'green' : 'neutral'} dot>{ready ? '本机可用' : '未启动'}</StatusBadge>
          </button>)}
        </div>
        <Button className="full-width" onClick={() => navigate('/devices')}>管理全部设备<ArrowRight size={14} /></Button>
      </Panel>
    </div>

    <div className="dashboard-secondary-grid">
      <Panel title="S0–S2 性能基线" subtitle={benchmarkMeta.degraded ? 'summary_table.csv 缺失，降级读取历史汇总；仅限静态无头基线' : '300 秒静态、无头、无 Arm 请求；不是飞行或相机任务 RTF'} action={<StatusBadge tone={benchmarkReady ? (benchmarkPass ? 'green' : 'neutral') : 'neutral'}>{benchmarkReady ? (benchmarkPass ? 'PASS' : '待核对') : '数据缺失'}</StatusBadge>}>
        {benchmarkReady ? <LineChart
          height={190}
          unit=""
          yMin={0.998}
          yMax={1.001}
          labels={benchmarks.map(row => row.tier)}
          series={[
            { name: 'RTF 均值', data: benchmarks.map(row => row.rtf_mean), color: '#39785b' },
            { name: 'RTF P10', data: benchmarks.map(row => row.rtf_p10), color: '#d99545' },
          ]}
          formatValue={value => Number(value).toFixed(4)}
        /> : <EmptyState compact title="性能基线证据缺失" description="未找到 results/sitl_benchmark/summary_table.csv 或历史汇总，不绘制推算曲线。" />}
        <div className="panel-inline-note"><ShieldCheck size={14} />目标 RTF ≥ 0.9；arming 状态未直接观测，不能写成“已核实未解锁”。{benchmarkMeta.degraded && benchmarkMeta.source ? ` 来源：${benchmarkMeta.source}` : ''}</div>
      </Panel>

      <Panel title="事件库构成" subtitle="v1 / 30 组固定种子；不是实拍识别结果" action={<button className="text-button" onClick={() => navigate('/events')}>打开事件库<ArrowRight size={13} /></button>}>
        {eventData.length ? <DonutChart data={eventData} centerValue={formatNumber(totals.events)} centerLabel="注入事件" /> : <EmptyState compact title="事件清单未找到" />}
        <div className="event-truth-row">
          <span><i className="tiny-dot green" />REAL <strong>{formatNumber(totals.truth_counts?.REAL)}</strong></span>
          <span><i className="tiny-dot orange" />DECOY <strong>{formatNumber(totals.truth_counts?.DECOY)}</strong></span>
          <span className="muted">诱饵占 {decoyPercent !== null ? `${decoyPercent}%` : '—'}</span>
        </div>
      </Panel>

      <Panel title="已验证运行" subtitle="仅展示有证据文件的技术验证" action={<button className="text-button" onClick={() => navigate('/evidence')}>全部证据<ArrowRight size={13} /></button>}>
        <div className="verified-list">
          <button onClick={() => navigate('/cockpit')}>
            <span className="verified-icon green"><CheckCircle2 size={17} /></span>
            <div><strong>单机 square 飞行</strong><span>PX4 SITL · 四航点 / RTL / 落地 / disarm</span></div>
            <StatusBadge tone="green">PASS</StatusBadge>
          </button>
          <button onClick={() => navigate('/devices?device=SITL-PX4-01')}>
            <span className="verified-icon blue"><CircleDot size={17} /></span>
            <div><strong>三机命名空间隔离</strong><span>sysid 1 / 2 / 3，只读位姿与端口</span></div>
            <StatusBadge tone="blue">仅隔离</StatusBadge>
          </button>
          <button onClick={() => navigate('/events?group=1')}>
            <span className="verified-icon orange"><Route size={17} /></span>
            <div><strong>事件生成与校验</strong><span>同种子复现、manifest 哈希、处方映射</span></div>
            <StatusBadge tone="green">PASS</StatusBadge>
          </button>
        </div>
        <div className="boundary-box"><TriangleAlert size={15} /><div>多机起飞/协同、HITL、真实样地、相机/风场/沉积和实拍模型指标尚未验证。</div></div>
      </Panel>
    </div>

    <Panel title="最近任务与运行记录" subtitle="任务草稿不会自动下发；历史飞行记录来自 2026-12-11" flush>
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr><th>记录</th><th>类型</th><th>设备 / 实例</th><th>结果</th><th>时间</th><th>数据范围</th><th /></tr></thead>
          <tbody>
            <tr className="clickable" onClick={() => navigate('/cockpit')}>
              <td><strong className="table-primary">四航点 square 飞行验证</strong><span className="table-secondary">MIS-SITL-20261211-01</span></td>
              <td>基础飞行验证</td><td>PX4 SITL 01</td>
              <td><StatusBadge tone="green" dot>历史完成</StatusBadge></td>
              <td>2026-12-11 04:22</td>
              <td><span className="scope-text">空场景 · 非果园航线</span></td>
              <td><ArrowRight size={15} /></td>
            </tr>
            <tr className="clickable" onClick={() => navigate('/devices')}>
              <td><strong className="table-primary">三机只读隔离检查</strong><span className="table-secondary">check_3_20261211_112020</span></td>
              <td>多机通信</td><td>/px4_0 … /px4_2</td>
              <td><StatusBadge tone="blue" dot>隔离通过</StatusBadge></td>
              <td>2026-12-11 11:20</td>
              <td><span className="scope-text">未 Arm / 未起飞 / 未协同</span></td>
              <td><ArrowRight size={15} /></td>
            </tr>
            {data?.missions?.filter(m => m.origin === 'MYSQL_DRAFT').slice(-2).reverse().map(mission => <tr key={mission.id}>
              <td><strong className="table-primary">{mission.name}</strong><span className="table-secondary">{mission.id}</span></td>
              <td>{mission.type}</td><td>{mission.device_id}</td>
              <td><StatusBadge tone="orange" dot>业务草稿</StatusBadge></td>
              <td>{mission.created_at?.replace('T', ' ').slice(0, 16)}</td>
              <td><span className="scope-text">未下发 · 未执行</span></td>
              <td /></tr>)}
          </tbody>
        </table>
      </div>
    </Panel>
  </div>
}
