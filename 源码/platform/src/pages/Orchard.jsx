import React, { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  TreePine, Map as MapIcon, Database, Box, Layers, Mountain,
  Crosshair, FileWarning, CheckCircle2, ArrowRight, Search, Download,
} from 'lucide-react'
import { api, useApp, downloadJson, formatNumber } from '../store.jsx'
import { PageHeader, Panel, Button, StatusBadge, Notice, KeyValue, EmptyState, Pagination, Input } from '../components/UI.jsx'
import OrchardLiveTab from '../components/OrchardLiveTab.jsx'
import { BarChart } from '../components/Charts.jsx'

export default function Orchard() {
  const { data, toast } = useApp()
  const navigate = useNavigate()
  const [tab, setTab] = useState('scene')
  const dem = data?.dem?.meta || {}
  const candidate = data?.dem?.candidate || {}
  const project = data?.project || {}
  const liveOrchard = data?.live_orchard || {}
  const designTreeCount = project.design_tree_count
  const designAreaMu = project.design_area_mu
  const liveTreeCount = liveOrchard.tree_count
  const demWidth = candidate.bounds_m?.maxx != null && candidate.bounds_m?.minx != null
    ? candidate.bounds_m.maxx - candidate.bounds_m.minx
    : dem.size_m?.x
  const demHeight = candidate.bounds_m?.maxy != null && candidate.bounds_m?.miny != null
    ? candidate.bounds_m.maxy - candidate.bounds_m.miny
    : dem.size_m?.y
  const demAreaMu = candidate.nominal_area_mu ?? dem.geometry_area_mu
  const showcase = data?.showcase || {}
  const trees = showcase.trees || []
  const database = data?.database || {}
  const dbCounts = database.counts || {}
  const plot = (database.plots || [])[0] || {}
  const activePlotId = plot.plot_id || 'P01'
  const dbTreeCount = dbCounts.tree
  const [treePage, setTreePage] = useState(1)
  const [treeSearch, setTreeSearch] = useState('')
  const [treeData, setTreeData] = useState(null)
  const [treeLoading, setTreeLoading] = useState(false)
  const [treeError, setTreeError] = useState('')

  useEffect(() => {
    if (tab !== 'trees') return undefined
    let alive = true
    setTreeLoading(true)
    setTreeError('')
    const timer = setTimeout(async () => {
      try {
        const params = new URLSearchParams({ plot_id: activePlotId, page: treePage, pageSize: 20 })
        if (treeSearch.trim()) params.set('q', treeSearch.trim())
        const result = await api(`/api/trees?${params}`)
        if (alive) setTreeData(result)
      } catch (err) {
        if (alive) setTreeError(err.message || '株级数据读取失败')
      } finally {
        if (alive) setTreeLoading(false)
      }
    }, 250)
    return () => { alive = false; clearTimeout(timer) }
  }, [tab, treePage, treeSearch, activePlotId])

  const exportTreeIndex = () => {
    downloadJson('mango-showcase-tree-index.json', {
      exported_at: new Date().toISOString(),
      notice: '仅导出展示场景 manifest 的 12 个 SHOW-T 坐标；不是正式株级属性表、真实树位或 UTM 数据。',
      trees,
    })
    toast(`${trees.length} 株展示索引已导出；不是 ${designTreeCount ?? '—'} 株正式属性表`)
  }

  return (<div className="page">
    <PageHeader eyebrow="DIGITAL ORCHARD / LIVE SITL" title="数字果园" description={`${formatNumber(liveTreeCount)} 株合成芒果园、真实 PX4 SITL 位姿与主路演示航线；地形、树 ID 和真实配准状态分开管理。`} actions={<>
      <Button icon={Download} onClick={exportTreeIndex}>导出展示索引</Button>
      <Button variant="primary" icon={Crosshair} onClick={() => navigate('/routes')}>航线与坐标配准</Button>
    </>} />

    <div className="metric-strip">
      <div className="metric-item"><div className="metric-label"><TreePine size={15} />设计规模</div><div className="metric-value">{formatNumber(designTreeCount)}<span>株 / 约 {designAreaMu ?? '—'} 亩</span></div><div className="metric-foot">3,300–5,500 株设计范围</div></div>
      <div className="metric-item"><div className="metric-label"><Box size={15} /> live 果园实例</div><div className="metric-value">{formatNumber(liveTreeCount)}<span>株</span></div><div className="metric-foot">唯一树 ID · 统一 2 倍尺度</div></div>
      <div className="metric-item"><div className="metric-label"><Mountain size={15} />候选 DEM</div><div className="metric-value">{demWidth != null && demHeight != null ? <>{Math.round(demWidth)} × {Math.round(demHeight)}<span>m</span></> : '—'}</div><div className="metric-foot">{demAreaMu != null ? `约 ${Number(demAreaMu).toFixed(1)} 亩 · 边界未确认` : '元数据缺失 · 边界未确认'}</div></div>
      <div className="metric-item"><div className="metric-label"><Database size={15} />MySQL 株级入库</div><div className="metric-value">{dbTreeCount !== undefined ? formatNumber(dbTreeCount) : '—'}<span>株</span></div><div className="metric-foot">{plot.plot_id ? `地块 ${plot.plot_id} · ${plot.data_origin || '—'} · 名义 ${plot.area_mu ?? '—'} 亩` : '尚未导入 MySQL'}</div></div>
    </div>

    <div className="sub-tabs">
      <button className={tab === 'scene' ? 'active' : ''} onClick={() => setTab('scene')}><Box size={15} />三维场景</button>
      <button className={tab === 'terrain' ? 'active' : ''} onClick={() => setTab('terrain')}><Mountain size={15} />地形与坐标</button>
      <button className={tab === 'trees' ? 'active' : ''} onClick={() => setTab('trees')}><TreePine size={15} />株级语义</button>
      <button className={tab === 'assets' ? 'active' : ''} onClick={() => setTab('assets')}><Layers size={15} />资产与授权</button>
    </div>

    {tab === 'scene' && <OrchardLiveTab />}

    {tab === 'terrain' && <div className="terrain-grid">
      <Panel title="公开 DEM 候选窗口" subtitle="Copernicus GLO-30 · EPSG:32647 · 真实公开数据管线测试" action={<StatusBadge tone="orange">SITE_UNCONFIRMED</StatusBadge>}>
        <KeyValue columns={2} items={[
          { label: '候选中心', value: '约 26.5°N / 101.7°E（非实测样地中心）' },
          { label: 'UTM 范围', value: `${candidate.bounds_m?.minx?.toFixed?.(2) || '—'}, ${candidate.bounds_m?.miny?.toFixed?.(2) || '—'} → ${candidate.bounds_m?.maxx?.toFixed?.(2) || '—'}, ${candidate.bounds_m?.maxy?.toFixed?.(2) || '—'}` },
          { label: '面积口径', value: demAreaMu != null ? `${demAreaMu} 亩（候选窗口名义值）` : '—' },
          { label: '高程范围', value: dem.elevation_m ? `${dem.elevation_m.min}–${dem.elevation_m.max} m` : '—' },
          { label: '平均 / 最大坡度', value: dem.slope_deg ? `${dem.slope_deg.mean}° / ${dem.slope_deg.max}°` : '—' },
          { label: '原始分辨率', value: '约 30 m；100 亩内仅约 9×9 格点' },
          { label: '源文件 SHA-256', value: <span className="mono small break-all">{dem.source_dem_sha256}</span> },
          { label: '边界已知', value: dem.bounds_known ? '是' : '否；bounds 仅为候选范围' },
        ]} />
      </Panel>
      <Panel title="坐标配准检查单" subtitle="完成前禁止把旧事件 x/y/z 导入新地形生成航线">
        <div className="checklist">
          {[
            ['确认真实地块边界与起飞点', false],
            ['取得可靠 RTK / 控制点与 UTM 原点', false],
            ['核对 DEM 南北朝向和高程基准', false],
            ['转换 UTM → ENU → PX4 home', false],
            ['校验旧事件树 ID 与空间位置', false],
            ['确认事件 z 与地形/冠层高度关系', false],
          ].map(([label, done]) => <div key={label} className={done ? 'done' : ''}><span>{done ? <CheckCircle2 size={16} /> : <FileWarning size={16} />}</span>{label}<StatusBadge tone={done ? 'green' : 'neutral'}>{done ? '完成' : '待完成'}</StatusBadge></div>)}
        </div>
      </Panel>
      <Panel title="高程与坡度（候选窗口）" subtitle="只描述该公开 DEM 窗口，不外推为真实果园条件">
        {dem.elevation_m && dem.slope_deg ? <>
          <BarChart horizontal height={170} data={[
            { label: '最低高程', value: dem.elevation_m.min, color: '#87a98d' },
            { label: '最高高程', value: dem.elevation_m.max, color: '#d4a45d' },
            { label: '平均坡度 ×5', value: dem.slope_deg.mean * 5, color: '#7898b0' },
            { label: '最大坡度 ×5', value: dem.slope_deg.max * 5, color: '#c8795f' },
          ]} valueSuffix="" />
          <p className="chart-footnote">高程单位 m；坡度项为便于同图显示乘以 5，实际数值见左侧字段。台地阶坎参数仍需现场或可靠资料核对。</p>
        </> : <EmptyState compact icon={Mountain} title="DEM 元数据缺失" description="results/dem_candidate_26p5_101p7/mango_terrain_meta.json 未随仓库分发，不展示默认高程/坡度数值。" />}
      </Panel>
    </div>}

    {tab === 'trees' && <>
      <Panel flush title="MySQL 株级属性表" subtitle={plot.plot_id ? `地块 ${plot.plot_id} · ${plot.name || ''} · 入库 ${formatNumber(treeData?.total ?? dbTreeCount ?? 0)} 株 · 来源 ${plot.data_origin || '—'}` : 'MySQL 尚未导入地块数据'} action={<div className="search-input"><Search size={15} /><Input value={treeSearch} onChange={event => { setTreeSearch(event.target.value); setTreePage(1) }} placeholder="搜索 tree_id / block_id" /></div>}>
        {treeError && <Notice tone="warning" title="株级数据读取失败">{treeError}</Notice>}
        {treeLoading && !treeData ? <EmptyState compact title="正在读取 MySQL 株级属性…" /> : (treeData?.items?.length ? <>
          <div className="table-wrap"><table className="data-table"><thead><tr><th>tree_id</th><th>行 / 列</th><th>X / Y / Z (m)</th><th>树高 m</th><th>冠幅 m</th><th>冠层体积 m³</th><th>健康等级</th><th>分块</th></tr></thead><tbody>
            {treeData.items.map(tree => <tr key={tree.tree_id}><td><strong className="table-primary">{tree.tree_id}</strong></td><td>{tree.row_no} / {tree.col_no}</td><td>{Number(tree.x).toFixed(1)} / {Number(tree.y).toFixed(1)} / {Number(tree.z).toFixed(1)}</td><td>{Number(tree.height_m).toFixed(2)}</td><td>{Number(tree.crown_diam_m).toFixed(2)}</td><td>{Number(tree.crown_volume_m3).toFixed(2)}</td><td>{tree.health_class}</td><td>{tree.block_id}</td></tr>)}
          </tbody></table></div>
          <Pagination page={treeData.page} pageSize={treeData.page_size} total={treeData.total} onPage={setTreePage} />
        </> : <EmptyState title="MySQL 尚无株级数据" description={`请先运行场景生成器将 ${formatNumber(designTreeCount)} 株写入 plot/tree 表；页面不编造株级属性。`} />)}
      </Panel>
      <Panel flush title={`展示模型 ${trees.length} 株索引（SHOW-T，仅展示）`} subtitle={`展示场景 manifest 的 ${trees.length} 个 SHOW-T 坐标；与 MySQL 正式属性表分开管理`}>
        <div className="table-wrap"><table className="data-table"><thead><tr><th>展示 ID</th><th>X / m</th><th>Y / m</th><th>Z / m</th><th>模型变体</th><th>坐标性质</th></tr></thead><tbody>
          {trees.map(tree => <tr key={tree.display_id}><td><strong className="table-primary">{tree.display_id}</strong></td><td>{tree.x_m}</td><td>{tree.y_m}</td><td>{tree.z_m}</td><td>variant {tree.variant}</td><td><span className="scope-text">仅展示位置，不是真实树位或正式属性表</span></td></tr>)}
        </tbody></table></div>
        <div className="table-footer"><span className="muted small">共 {trees.length} 条展示记录；MySQL 正式株级表 {formatNumber(dbTreeCount ?? 0)} 株，两者不混用。</span><Button size="sm" onClick={() => navigate('/events')}>查看事件如何按 tree_id 关联<ArrowRight size={14} /></Button></div>
      </Panel>
    </>}

    {tab === 'assets' && <div className="terrain-grid">
      <Panel title="已入库资产" subtitle="模型、材质与作者授权以源目录 ASSET_CREDITS.md 为准">
        <KeyValue items={[
          { label: '展示场景', value: 'mango_orchard_showcase.glb（约 9.25 MB，纹理内嵌）' },
          { label: '精细 imported 场景', value: 'imported_orchard_scene.glb（约 78.39 MB，不作为 Web 首屏）' },
          { label: '树木资产', value: 'Jagobo Tropical Mango Trees 拆分变体 + 阔叶树等' },
          { label: '地面材质', value: 'Poly Haven CC0 草地 / 土壤 / 树皮' },
          { label: '其他模型', value: '无人机、工人、岩石等；逐个保留来源与许可' },
          { label: 'Web 图标', value: 'Lucide React（ISC），不使用第三方平台专有图标' },
        ]} />
      </Panel>
      <Panel title="使用约束">
        <ul className="check-list pending"><li>CC-BY 等要求署名的模型不得移除作者信息。</li><li>写实模型仅适合近景展示；批量场景必须减面和 LOD。</li><li>公开 DEM 按 Copernicus 条款保留 attribution 与 DOI。</li><li>实拍异常图必须取得园主书面授权，仿真渲染不能冒充实拍。</li><li>不将候选公开 DEM 或合成场景称为“合作果园真实复刻”。</li></ul>
        <Button onClick={() => navigate('/evidence')}>查看复现与证据索引<ArrowRight size={14} /></Button>
      </Panel>
    </div>}
  </div>
)
}
