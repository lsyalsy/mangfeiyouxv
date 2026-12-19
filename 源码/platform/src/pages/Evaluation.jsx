import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  BarChart3, Gauge, ScanLine, Route, Wind, ShieldCheck,
  CheckCircle2, Clock3, LockKeyhole, Download, ArrowRight, FlaskConical,
} from 'lucide-react'
import { useApp, downloadCsv } from '../store.jsx'
import { PageHeader, Panel, Button, StatusBadge, Notice, EmptyState, KeyValue } from '../components/UI.jsx'
import { BarChart, LineChart } from '../components/Charts.jsx'

const metricGroups = [
  { group: '平台与仿真', items: [
    ['RTF', '≥0.9', 'S0/S1/S2 均值 1.0', 'PASS_SCOPE'],
    ['轨迹跟踪误差', '≤1 m', '未形成正式统计', 'PENDING'],
    ['单次推演', '≤10 min', '尚未运行完整调度推演', 'PENDING'],
  ]},
  { group: '调度与作业', items: [
    ['最小间隔', '≥5 m / 冲突 0 次', '多机协同与冲突消解未验证', 'PENDING'],
    ['平均任务时延', '≤5 min', '无真实/仿真任务统计', 'PENDING'],
    ['任务完成率', '≥95%', '仅单次 square 流程完成', 'PARTIAL'],
    ['覆盖率增益', '≥10%', '尚无三方案对照实验', 'PENDING'],
    ['作业时间缩短', '≥15%', '尚无基线对照实验', 'PENDING'],
  ]},
  { group: '感知与点云', items: [
    ['实拍精确率 / 召回率', '≥0.85 / ≥0.85', '图库授权、采集和模型评测未完成', 'BLOCKED'],
    ['OOD AUROC', '≥0.90', '未完成实拍 OOD 评测', 'BLOCKED'],
    ['单木分割 F1', '≥0.85', '合成回归 F1=1.0，不是真实精度', 'SYNTHETIC'],
    ['树高误差', '≤10%', '合成中位数相对误差约 0.76%', 'SYNTHETIC'],
    ['冠层体积误差', '≤15%', '需真实点云真值', 'BLOCKED'],
  ]},
  { group: '喷施与安全', items: [
    ['株级着药率', '≥90%', '沉积插件与真实试验未完成', 'PENDING'],
    ['漏喷 / 重喷', '各 ≤5%', '未开展沉积评价', 'PENDING'],
    ['安全事件响应', '≤2 s', '实时通道未进行端到端测试', 'PENDING'],
  ]},
]

export default function Evaluation() {
  const { data, toast } = useApp()
  const navigate = useNavigate()
  const [tab, setTab] = useState('benchmark')
  const benchmark = data?.benchmark || []
  const benchmarkMeta = data?.benchmark_meta || {}
  const pointcloud = data?.midterm?.runtime_evidence?.pointcloud
  const rows = benchmark
  const hasResourceData = rows.some(row => row.cpu_mean_pct !== null && row.cpu_mean_pct !== undefined
    && row.mem_peak_mb !== null && row.mem_peak_mb !== undefined)
  const benchmarkPass = rows.length > 0 && rows.every(row => row.status === 'PASS')

  const exportBenchmark = () => {
    downloadCsv('mango-sitl-benchmark-evidence.csv', rows.map(row => ({
      场景: row.tier, 状态: row.status, RTF均值: row.rtf_mean, RTF_P10: row.rtf_p10,
      时长秒: row.duration_s, 样本数: row.measured_samples, CPU均值百分比: row.cpu_mean_pct,
      内存峰值MB: row.mem_peak_mb, 范围: row.scope, Arm请求: row.arm_requests_sent_by_driver,
      Arm状态证据: row.arming_state_evidence,
    })))
    toast('性能基线已导出，包含测试范围与 arming 证据限制')
  }

  return (<div className="page">
    <PageHeader eyebrow="EVALUATION & REPRODUCIBILITY" title="推演与评价" description="按证据成熟度展示指标：历史实测、合成回归、待验证和受阻项分开，不用单一分数掩盖边界。" actions={<Button icon={Download} onClick={exportBenchmark} disabled={!rows.length}>导出性能 CSV</Button>} />
    <Notice tone="warning" title="RTF≈1.0 只代表 S0–S2 静止、无头、无 Arm 请求的 300 秒基线">未直接观测 arming 状态，不能写成“已核实未解锁”；也不能外推为飞行、相机、风场、沉积或多机调度性能。</Notice>

    <div className="sub-tabs">
      <button className={tab === 'benchmark' ? 'active' : ''} onClick={() => setTab('benchmark')}><Gauge size={15} />性能基线</button>
      <button className={tab === 'metrics' ? 'active' : ''} onClick={() => setTab('metrics')}><BarChart3 size={15} />指标矩阵</button>
      <button className={tab === 'perception' ? 'active' : ''} onClick={() => setTab('perception')}><ScanLine size={15} />点云与感知</button>
      <button className={tab === 'experiments' ? 'active' : ''} onClick={() => setTab('experiments')}><FlaskConical size={15} />对照实验</button>
    </div>

    {tab === 'benchmark' && <>
      {(benchmarkMeta.degraded || (benchmarkMeta.missing_fields || []).length > 0) && <Notice tone={benchmarkMeta.degraded ? 'warning' : 'info'} title={benchmarkMeta.degraded ? '性能基线原始 CSV 缺失，已降级展示' : '性能基线读取派生 CSV，部分字段留空'}>
        {benchmarkMeta.note} 当前来源：{benchmarkMeta.source || '无'}；缺失字段：{(benchmarkMeta.missing_fields || []).join('、') || '—'}。不从其他来源编造数值。
      </Notice>}
      {!rows.length ? <EmptyState icon={BarChart3} title="性能基线证据缺失" description="未找到 results/sitl_benchmark/summary_table.csv 或历史汇总，不绘制推算曲线。" /> : <>
        <div className="metric-strip">
          {benchmark.map(row => <div className="metric-item" key={row.tier}><div className="metric-label"><span className={`tier-badge tier-${row.tier}`}>{row.tier}</span>{row.tier === 'S0' ? '空地形' : row.tier === 'S1' ? '1000 株' : '4000 株'}</div><div className="metric-value">{Number(row.rtf_mean).toFixed(3)}<span>RTF 均值</span></div><div className="metric-foot"><CheckCircle2 size={13} className="text-green" />P10 {Number(row.rtf_p10).toFixed(4)} · {row.duration_s} s</div></div>)}
          <div className="metric-item"><div className="metric-label"><Clock3 size={15} />有效样本</div><div className="metric-value">{benchmark[0]?.measured_samples ?? '—'}<span>点 / 每档</span></div><div className="metric-foot">clock_seen / completed / valid</div></div>
        </div>
        <div className="evaluation-grid">
          <Panel title="RTF 均值与 P10" subtitle="纵轴范围放大以显示差异；目标 ≥0.9" action={<StatusBadge tone={benchmarkPass ? 'green' : 'neutral'}>{benchmarkPass ? 'PASS' : '待核对'}</StatusBadge>}>
            <LineChart height={245} labels={benchmark.map(r => r.tier)} yMin={0.998} yMax={1.001} series={[
              { name: 'RTF 均值', data: benchmark.map(r => r.rtf_mean), color: '#39785b' },
              { name: 'RTF P10', data: benchmark.map(r => r.rtf_p10), color: '#d99545' },
            ]} formatValue={v => Number(v).toFixed(4)} />
          </Panel>
          <Panel title="资源占用" subtitle={hasResourceData ? '历史采集值；不是当前实时 CPU / 内存' : 'CPU / 内存明细缺失，不展示推算值'}>
            {hasResourceData ? <>
              <BarChart height={245} data={benchmark.map(row => ({ label: row.tier, value: row.cpu_mean_pct, color: '#79a58a' }))} valueSuffix="%" />
              <div className="resource-summary">{benchmark.map(row => <div key={row.tier}><span>{row.tier} 峰值内存</span><strong>{row.mem_peak_mb} MB</strong></div>)}</div>
            </> : <EmptyState compact icon={BarChart3} title="资源明细缺失" description="派生 CSV 中 CPU 均值与内存峰值字段留空（源 midterm 历史汇总未提供），不编造数值。" />}
          </Panel>
        </div>
        <Panel title="原始基线记录" subtitle={benchmarkMeta.source ? `来源：${benchmarkMeta.source}` : '结果来自 results/sitl_benchmark/summary_table.csv'} flush>
          <div className="table-wrap"><table className="data-table"><thead><tr><th>档位</th><th>状态</th><th>RTF 均值</th><th>RTF P10</th><th>最低</th><th>时长</th><th>CPU 均值</th><th>内存峰值</th><th>样本</th></tr></thead><tbody>
            {benchmark.map(row => <tr key={row.tier}><td><strong>{row.tier}</strong></td><td><StatusBadge tone={row.status === 'PASS' ? 'green' : 'neutral'}>{row.status || '—'}</StatusBadge></td><td>{row.rtf_mean != null ? Number(row.rtf_mean).toFixed(3) : '—'}</td><td>{row.rtf_p10 != null ? Number(row.rtf_p10).toFixed(4) : '—'}</td><td>{row.rtf_min != null ? Number(row.rtf_min).toFixed(4) : '—'}</td><td>{row.elapsed_s != null ? `${row.elapsed_s} s` : '—'}</td><td>{row.cpu_mean_pct != null ? `${row.cpu_mean_pct}%` : '—'}</td><td>{row.mem_peak_mb != null ? `${row.mem_peak_mb} MB` : '—'}</td><td>{row.measured_samples ?? '—'}</td></tr>)}
          </tbody></table></div>
        </Panel>
      </>}
    </>}

    {tab === 'metrics' && <div className="metric-matrix">{metricGroups.map(group => <Panel key={group.group} title={group.group} flush>
      <table className="data-table"><thead><tr><th>指标</th><th>目标</th><th>当前证据 / 状态</th><th>成熟度</th></tr></thead><tbody>{group.items.map(([name, target, current, status]) => <tr key={name}><td><strong>{name}</strong></td><td>{target}</td><td><span className="scope-text">{current}</span></td><td><StatusBadge tone={status === 'PASS_SCOPE' ? 'green' : status === 'SYNTHETIC' ? 'blue' : status === 'PARTIAL' ? 'orange' : 'neutral'}>{status === 'PASS_SCOPE' ? '限定范围通过' : status === 'SYNTHETIC' ? '仅合成回归' : status === 'PARTIAL' ? '部分验证' : status === 'BLOCKED' ? '数据受阻' : '待验证'}</StatusBadge></td></tr>)}</tbody></table>
    </Panel>)}</div>}

    {tab === 'perception' && <div className="evaluation-grid">
      <Panel title="点云合成算法回归" subtitle="SYNTHETIC_TEST / 16 株；不是真实果园精度" action={<StatusBadge tone="blue">仅算法回归</StatusBadge>}>
        <div className="synthetic-score"><strong>1.000</strong><span>合成数据 F1</span><Notice tone="warning">16/16 匹配、FP=0、FN=0 只说明在该合成输入上的流程回归通过，不能写成真实单木分割准确率。</Notice></div>
        <KeyValue columns={2} items={[
          { label: '树高中位相对误差', value: '0.765%（合成）' },
          { label: '树高平均绝对误差', value: '0.0269 m（合成）' },
          { label: '冠幅中位相对误差', value: '3.009%（合成）' },
          { label: '冠幅平均绝对误差', value: '0.0648 m（合成）' },
          { label: '输入 SHA-256', value: <span className="mono small break-all">dcf04b306bbb590d76c133f0b3286997f0a29b3d176caad7239f6bbc28288062</span> },
          { label: '真实点云 / 真值', value: '未接入' },
        ]} />
      </Panel>
      <Panel title="实拍图库与检测" subtitle="真实识别、OOD 与虚警指标必须独立报告">
        <EmptyState icon={ScanLine} title="图库 DATA_NOT_READY" description="尚未取得足够的实拍虫害、病害、长势、异物、火点和 OOD 图像，也未完成授权、双标注和模型训练。不能用事件注入或仿真渲染图替代。" action={<Button onClick={() => navigate('/evidence')}>查看数据准备边界</Button>} />
      </Panel>
      <Panel title="后续真实评测要求" subtitle="避免把注入事件的处置结果当成检测精度">
        <ul className="check-list"><li>实拍集按类别、远景/中景/特写与树株分组划分，防止数据泄漏。</li><li>报告 precision、recall、虚警率与 OOD AUROC，并保留混淆矩阵。</li><li>诱饵点用于检验误喷，不能将 DECOY 真值直接当作模型预测。</li><li>事件库、bag、参数 YAML 与输入哈希共同支撑复算。</li></ul>
      </Panel>
    </div>}

    {tab === 'experiments' && <div className="experiment-grid">
      <Panel className="span-2" title="实验导入与历史回放" subtitle="统一实验格式校验后归档；历史回放强制标注“历史回放（非实时/只读）”">
        <p>在“实验与回放”页可导入符合 schema 的实验结果目录或 zip 压缩包，查看任务参数、指标、校验状态、来源与轨迹回放。下方为尚未执行的三类正式对照实验计划，不与已导入结果混写。</p>
        <div className="page-actions"><Button variant="primary" icon={FlaskConical} onClick={() => navigate('/experiments')}>打开实验与回放</Button></div>
      </Panel>
      {[
        ['三方案对照', '人工排班 / 单机定高 / 本方案调度', '3 种航线或调度方案 × 3 类地形 × 30 组事件 × 2 次重复', '尚未执行'],
        ['诱饵与虚喷专项', '反光膜、果袋、枯叶堆、水渍、地膜', '每架次 3–5 个诱饵；记录误喷与复核，而非只看事件覆盖率', '尚未执行'],
        ['性能包络 S3–S5', '相机、风场/沉积、事件+Rerun', '在 S0–S2 之后逐步增加负载，记录飞行与相机场景 RTF', '尚未执行'],
      ].map(([title, subtitle, desc, status]) => <Panel key={title}><div className="experiment-head"><span className="experiment-icon"><Route size={20} /></span><StatusBadge tone="neutral">{status}</StatusBadge></div><h3>{title}</h3><p className="experiment-subtitle">{subtitle}</p><p>{desc}</p><Button size="sm" disabled icon={LockKeyhole}>暂无实验结果</Button></Panel>)}
      <Panel className="span-2" title="复现三件套" subtitle="报告图必须能由固定输入重算，否则不计入结论">
        <div className="reproduce-three"><div><DatabaseIcon /><strong>事件库 JSON</strong><span>版本、种子、策略与 SHA-256</span></div><div><Clock3 size={22} /><strong>ROS bag / ULog</strong><span>真实飞行与话题记录</span></div><div><FlaskConical size={22} /><strong>参数 YAML</strong><span>版本矩阵、阈值与运行配置</span></div></div>
      </Panel>
    </div>}
  </div>
)
}

function DatabaseIcon(props) { return <BarChart3 size={22} /> }
