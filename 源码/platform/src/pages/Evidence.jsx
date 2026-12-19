import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Database, FileCheck2, Download, FolderOpen, CheckCircle2,
  XCircle, Clock3, Plane, RadioTower, Mountain, ScanLine,
  ExternalLink, ShieldAlert, Copy, Check,
} from 'lucide-react'
import { api, useApp, downloadJson, formatNumber } from '../store.jsx'
import { PageHeader, Panel, Button, StatusBadge, Notice, KeyValue } from '../components/UI.jsx'

function buildEvidenceItems({ summary = {}, benchmark = [], manifest = {} }) {
  const unit = summary.unit_tests || {}
  const events = summary.events || {}
  const benchRow = benchmark[0] || {}
  const unitDate = unit.generated_at ? unit.generated_at.slice(0, 10) : '日期未知'
  const eventGroups = events.groups ?? manifest.group_count
  const eventTotal = events.total ?? manifest.totals?.events
  const benchResult = benchmark.length
    ? `每档 ${benchRow.duration_s ?? '—'} s、有效样本 ${benchRow.measured_samples ?? '—'}、RTF 均值 ${benchRow.rtf_mean != null ? Number(benchRow.rtf_mean).toFixed(3) : '—'}`
    : '性能基线证据缺失'
  return [
    { id: 'offline', icon: FileCheck2, title: '离线验收与单元测试', status: 'PASS', tone: 'green', result: `midterm 报告 ${formatNumber(unit.count)} 项 unittest OK`, path: '源码/results/midterm_offline_status.json', detail: `${unitDate} 历史报告（midterm_offline_status.json#unit_tests）；此处只读取结果，不在打开网页时重新执行测试。`, action: '/evidence' },
    { id: 'flight', icon: Plane, title: '单机 PX4 SITL 飞行', status: 'PASS_SITL', tone: 'green', result: '四航点、Offboard、AUTO_RTL、landed、disarmed、COMPLETE', path: '源码/results/sitl_runs/flight_square_20261211_042211/', detail: '含 10.9 MB 真实 ULog、话题文本、航点和控制器日志；不是 HITL、真机或果园航线。', action: '/cockpit' },
    { id: 'multi', icon: RadioTower, title: '三机命名空间与只读隔离', status: 'ISOLATION_ONLY', tone: 'blue', result: 'sysid 1/2/3、/px4_0..2、global position 与端口隔离', path: '源码/results/multi_sitl/check_3_20261211_112020/isolation_summary.json', detail: '未 Arm、未起飞；多机编队、冲突消解和协同调度未验证。', action: '/devices' },
    { id: 'dem', icon: Mountain, title: '公开 DEM 与果园 Gazebo 加载', status: 'SITE_BLOCKED', tone: 'orange', result: 'GLO-30 候选地形、1000/4000 株与合并世界已实载，/clock 正常', path: '源码/results/dem_candidate_26p5_101p7/', detail: 'PUBLIC_DEM_SITE_UNCONFIRMED；真实边界、事件/起飞点/UTM 配准和果园内首飞未完成。', action: '/orchard' },
    { id: 'bench', icon: Clock3, title: 'S0–S2 静态性能基线', status: 'PASS_SCOPE', tone: 'green', result: benchResult, path: '源码/results/sitl_benchmark/summary_table.csv', detail: '派生 CSV 来源见同目录 README.md；无头、静态、驱动未发 Arm 请求；arming 未直接观测，不是飞行/相机/风场 RTF。', action: '/evaluation' },
    { id: 'events', icon: Database, title: '事件库 v1 与哈希清单', status: 'PASS', tone: 'green', result: `${eventGroups ?? '—'} 组 / ${formatNumber(eventTotal)} 条；manifest 含 seed 与 sha256`, path: '源码/events/out/manifest_v1.json', detail: '旧 v1 保持 v1_recheck；新默认 suspected_spray15 不得回写旧文件。事件坐标未与新 DEM 配准。', action: '/events' },
    { id: 'pointcloud', icon: ScanLine, title: '点云合成与实拍图库', status: 'MIXED', tone: 'orange', result: '合成 16 株回归通过；真实点云真值与实拍图库未就绪', path: '源码/results/pointcloud_synthetic.json', detail: 'F1=1.0 仅限 SYNTHETIC_TEST；图库审核为 DATA_NOT_READY，不代表真实检测精度。', action: '/evaluation' },
  ]
}

const blocked = [
  ['多机起飞、编队、冲突消解与协同', '需要后续飞行实验与调度算法验证'],
  ['HITL、Pixhawk 与真实传感器', '硬件到货、资产登记、固件与安全链路尚未完成'],
  ['真实样地、UTM/ENU/home 配准与果园首飞', '需确认边界、控制点、障碍物与起降区'],
  ['S3–S5、相机、风场、沉积和飞行 RTF', '未运行，不得由 S0–S2 外推'],
  ['真实点云、实拍图库、检测精度与 OOD', '需采集授权、真值标注、训练与独立评测'],
  ['航路网优化、NSGA-II 与三方案对照', '属于后续阶段，当前仅提供基础航点编辑与 MySQL 草稿'],
]

export default function Evidence() {
  const { data, toast } = useApp()
  const navigate = useNavigate()
  const [copied, setCopied] = useState('')
  const handoff = data?.handoff || {}
  const summary = data?.evidence_summary || {}
  const benchmark = data?.benchmark || []
  const evidenceItems = buildEvidenceItems({ summary, benchmark, manifest: data?.manifest || {} })
  const stage1 = summary.stage1 || {}
  const eventSummary = summary.events || {}
  const unitCount = summary.unit_tests?.count

  const exportBundle = async () => {
    try {
      const bundle = await api('/api/evidence/bundle')
      bundle.platform_evidence_index = evidenceItems.map(({ id, title, status, result, path, detail }) => ({ id, title, status, result, path, detail }))
      bundle.runtime_note = '证据包为索引与现有 JSON 汇总，不包含 ULog/DEM 大文件，也不重新执行验证。'
      downloadJson(`mango-evidence-index-${new Date().toISOString().slice(0, 10)}.json`, bundle)
      toast('证据索引已导出；原始大文件请按路径在工作区查找')
    } catch (error) { toast(error.message, 'error') }
  }

  const copyPath = async path => {
    try { await navigator.clipboard.writeText(path); setCopied(path); toast('证据相对路径已复制'); setTimeout(() => setCopied(''), 1600) }
    catch { toast('请手动选择路径', 'warning') }
  }

  return (<div className="page">
    <PageHeader eyebrow="EVIDENCE LEDGER" title="证据与复现" description="每一项“已通过”都绑定范围、文件与未验证项。网页不修改原始证据，也不把历史记录变成实时状态。" actions={<Button variant="primary" icon={Download} onClick={exportBundle}>导出证据索引</Button>} />
    <Notice tone="info" title={`最新运行交接：${handoff.updated_at ? handoff.updated_at.slice(0, 10) : '—'} 收口`}>阶段一既定范围已完成；不代表多机飞行、真实样地、HITL 或全任务性能验收。权威项目口径仍以当前《芒飞有序_项目申报书.docx》为准。</Notice>
    <Notice tone="warning" title="云端仓库缺少部分运行明细，相关页面已降级显示">
      本页为证据索引；源码/results/sitl_runs/ 与 源码/results/orchard_live/evidence/ 未随仓库分发，也未在 Release 中提供。性能基线读取派生 CSV（源码/results/sitl_benchmark/summary_table.csv，说明见同目录 README.md；rtf_min/CPU/内存字段留空不编造）；驾驶舱历史回放与轨迹曲线显示缺失提示，详细影响见 云端运行交接.md 第 11 节。
    </Notice>

    <div className="evidence-summary">
      <div><strong>{formatNumber(unitCount)}</strong><span>midterm 单元测试</span><StatusBadge tone="green">历史 PASS</StatusBadge></div>
      <div><strong>{stage1.pass ?? '—'} / {stage1.fail ?? '—'}</strong><span>WSL 阶段检查 PASS / FAIL</span><StatusBadge tone="green">{stage1.warn ?? '—'} WARN</StatusBadge></div>
      <div><strong>{eventSummary.groups ?? '—'} / {formatNumber(eventSummary.total)}</strong><span>事件组 / 事件条数</span><StatusBadge tone="blue">哈希清单</StatusBadge></div>
      <div><strong>{summary.benchmark?.tiers ?? '—'}</strong><span>静态性能档位</span><StatusBadge tone="green">限定范围</StatusBadge></div>
    </div>

    <div className="evidence-list">
      {evidenceItems.map(item => <Panel key={item.id} className="evidence-item" flush>
        <div className="evidence-item-main">
          <span className={`evidence-icon tone-${item.tone}`}><item.icon size={21} /></span>
          <div className="evidence-content">
            <div className="evidence-title"><h2>{item.title}</h2><StatusBadge tone={item.tone}>{item.status}</StatusBadge></div>
            <strong className="evidence-result">{item.result}</strong>
            <p>{item.detail}</p>
            <div className="evidence-path"><FolderOpen size={13} /><code>{item.path}</code><button title="复制路径" onClick={() => copyPath(item.path)}>{copied === item.path ? <Check size={13} /> : <Copy size={13} />}</button></div>
          </div>
          <Button size="sm" variant="ghost" onClick={() => navigate(item.action)}>查看页面<ExternalLink size={13} /></Button>
        </div>
      </Panel>)}
    </div>

    <Panel title="尚未解除的阻塞项" subtitle="这些内容不应出现在“已完成”成果或真实指标承诺中">
      <div className="blocked-grid">{blocked.map(([title, detail]) => <div key={title}><XCircle size={17} /><span><strong>{title}</strong><p>{detail}</p></span></div>)}</div>
    </Panel>

    <Panel title="复跑入口（WSL）" subtitle="以下为项目已有脚本摘要；运行前需进入 Ubuntu 并按交接文档 source ROS 环境" flush>
      <div className="table-wrap"><table className="data-table"><thead><tr><th>用途</th><th>命令 / 脚本</th><th>注意</th></tr></thead><tbody>
        {handoff.next_commands?.slice(1, 6).map(command => <tr key={command}><td><code className="command-cell">{command}</code></td><td><span className="scope-text">在源码目录 / 已配置环境执行</span></td><td><Button size="xs" variant="ghost" icon={Copy} onClick={() => copyPath(command)}>复制</Button></td></tr>)}
      </tbody></table></div>
      <div className="evidence-footer-note"><ShieldAlert size={15} />不要在 /mnt/d 中文路径下 colcon 构建 PX4/px4_msgs；运行 ROS 前 unset PYTHONPATH；长时间任务需保留 keepalive 并检查进程是否仍存在。</div>
    </Panel>
  </div>
)
}
