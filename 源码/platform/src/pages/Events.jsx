import React, { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Search, Download, AlertTriangle, Bug, Leaf, HelpCircle, Flame,
  MapPin, ShieldQuestion, FlaskConical, Check, RotateCcw, ChevronRight,
} from 'lucide-react'
import { api, useApp, downloadCsv, formatNumber, categoryLabels, actionLabels, truthLabels, disposalLabels } from '../store.jsx'
import {
  PageHeader, Panel, Button, Input, Select, StatusBadge, Drawer, Field,
  Textarea, Notice, KeyValue, Pagination, EmptyState, Modal,
} from '../components/UI.jsx'

const categoryIcons = { PEST: Bug, DISEASE: AlertTriangle, GROWTH: Leaf, FOREIGN: HelpCircle, FIRE: Flame }
const categoryTones = { PEST: 'orange', DISEASE: 'yellow', GROWTH: 'green', FOREIGN: 'blue', FIRE: 'red' }
const actionTones = { SPRAY_UP: 'orange', STOP: 'red', RECHECK: 'blue' }

export default function Events() {
  const { toast, refresh, canWrite, data: bootstrapData } = useApp()
  const db = bootstrapData?.database || {}
  const manifestTotals = bootstrapData?.manifest?.totals || {}
  const dbEventCount = db.counts?.event
  const manifestEventCount = manifestTotals.events
  const eventCategories = ['PEST', 'DISEASE', 'GROWTH', 'FOREIGN', 'FIRE']
  const categoryConsistent = eventCategories.every(key =>
    Number(db.event_category_counts?.[key]) === Number(manifestTotals.category_counts?.[key]))
  const eventConsistent = dbEventCount !== undefined
    && dbEventCount === manifestEventCount && categoryConsistent
  const [params, setParams] = useSearchParams()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [group, setGroup] = useState(Number(params.get('group')) || 1)
  const [category, setCategory] = useState('')
  const [truth, setTruth] = useState('')
  const [disposal, setDisposal] = useState('')
  const [action, setAction] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(12)
  const [selected, setSelected] = useState(null)
  const [reviewNote, setReviewNote] = useState('')
  const [savingReview, setSavingReview] = useState(false)
  const [testOpen, setTestOpen] = useState(false)
  const [testForm, setTestForm] = useState({ disposal: 'SUSPECTED', severity: 2, truth_label: 'REAL', policy: 'suspected_spray15' })
  const [testResult, setTestResult] = useState(null)
  const [testing, setTesting] = useState(false)

  const load = async () => {
    setLoading(true)
    const search = new URLSearchParams({ group, category, truth, disposal, action, q: query, page, pageSize })
    try {
      const result = await api(`/api/events?${search}`)
      setData(result)
    } catch (error) { toast(error.message, 'error') }
    finally { setLoading(false) }
  }

  useEffect(() => { load() }, [group, category, truth, disposal, action, page, pageSize])
  useEffect(() => {
    const timer = setTimeout(() => { setPage(1); load() }, 350)
    return () => clearTimeout(timer)
  }, [query])

  const chooseGroup = value => {
    setGroup(value); setPage(1)
    setParams(value === 1 ? {} : { group: String(value) }, { replace: true })
  }

  const openEvent = event => {
    setSelected(event)
    setReviewNote(event.platform_review?.note || '')
  }

  const review = async status => {
    if (!canWrite) return
    setSavingReview(true)
    try {
      await api('/api/events/review', { method: 'POST', body: { group, event_id: selected.event_id, status, note: reviewNote } })
      toast(status === 'REOPENED' ? '已清除 MySQL 复核记录，原事件未修改' : '复核结果已保存到 MySQL')
      await load(); await refresh()
      const updated = await api(`/api/events?group=${group}&page=${page}&pageSize=${pageSize}`)
      const fresh = updated.items.find(item => item.event_id === selected.event_id)
      if (fresh) setSelected(fresh)
    } catch (error) { toast(error.message, 'error') }
    finally { setSavingReview(false) }
  }

  const exportFiltered = async () => {
    try {
      const result = await api(`/api/events?group=${group}&category=${category}&truth=${truth}&disposal=${disposal}&action=${action}&q=${encodeURIComponent(query)}&page=1&pageSize=500`)
      downloadCsv(`mango-events-g${String(group).padStart(2, '0')}-filtered.csv`, result.items.map(e => ({
        事件编号: e.event_id, 树木ID: e.tree_id || '', 类别: categoryLabels[e.category], 严重度: e.severity,
        真伪: truthLabels[e.truth_label], 处置: disposalLabels[e.disposal], 原动作: actionLabels[e.action],
        原状态: e.status, X: e.x, Y: e.y, Z: e.z, 证据索引: e.evidence_img,
        本机复核: e.platform_review?.status || '', 复核备注: e.platform_review?.note || '',
        数据范围: 'SYNTHETIC_INJECTION; v1_recheck; coordinates not registered to new DEM',
      })))
      toast(`已导出当前筛选的 ${result.items.length} 条事件`)
    } catch (error) { toast(error.message, 'error') }
  }

  const runTest = async event => {
    event.preventDefault()
    setTesting(true)
    try { setTestResult(await api('/api/prescription/test', { method: 'POST', body: testForm })) }
    catch (error) { toast(error.message, 'error') }
    finally { setTesting(false) }
  }

  const resetFilters = () => {
    setCategory(''); setTruth(''); setDisposal(''); setAction(''); setQuery(''); setPage(1)
  }

  return (<div className="page">
    <PageHeader eyebrow="EVENT LIBRARY / v1 只读" title="事件与处方" description={`${bootstrapData?.manifest?.group_count ?? 30} 组、${formatNumber(manifestEventCount ?? 3676)} 条固定种子注入事件。事件坐标尚未与候选 DEM、UTM 和起飞点配准。`} actions={<>
      <Button icon={FlaskConical} onClick={() => setTestOpen(true)}>处方规则试算</Button>
      <Button icon={Download} onClick={exportFiltered}>导出筛选</Button>
    </>} />
    <Notice tone="warning" title="注入事件 ≠ 实拍识别结果；v1 疑似事件按旧规则 RECHECK">
      新生成器默认 suspected_spray15（疑似轻度 +15%），但本页读取的是已归档 v1，不能用新策略覆盖旧动作。证据图路径仅为索引，不代表图片文件已采集或授权。
    </Notice>
    {dbEventCount !== undefined && <Notice tone={eventConsistent ? 'info' : 'warning'} title="MySQL 事件表核对">
      MySQL event 表 {formatNumber(dbEventCount)} 条（{eventCategories.map(key => `${categoryLabels[key]} ${formatNumber(db.event_category_counts?.[key] ?? 0)}`).join(' / ')}）；{eventConsistent ? `与 v1 manifest（${formatNumber(manifestEventCount)} 条 / ${bootstrapData?.manifest?.group_count ?? '—'} 组）分类计数一致。` : `与 v1 manifest（${formatNumber(manifestEventCount)} 条）不一致，请核对导入数据。`}
    </Notice>}
    {!canWrite && <Notice tone="info" title="当前为只读查看者">事件查询、筛选、导出和处方规则试算均可用；人工复核、修改备注与清除复核需要编辑成员或管理员权限。</Notice>}

    <div className="event-category-grid">
      {Object.entries(categoryLabels).map(([key, label]) => {
        const Icon = categoryIcons[key]
        const active = category === key
        return <button key={key} className={`event-category-card ${active ? 'active' : ''}`} onClick={() => { setCategory(active ? '' : key); setPage(1) }}>
          <span className={`event-cat-icon tone-${categoryTones[key]}`}><Icon size={19} /></span>
          <span><strong>{label}</strong><small>{data?.category_counts?.[key] ?? '—'} 条 / 当前组</small></span>
          <ChevronRight size={15} />
        </button>
      })}
    </div>

    <Panel flush>
      <div className="table-toolbar event-toolbar">
        <div className="search-input"><Search size={16} /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="事件 ID、树 ID、证据文件名" /></div>
        <Select value={group} onChange={e => chooseGroup(Number(e.target.value))} aria-label="事件组">{Array.from({ length: 30 }, (_, i) => <option key={i + 1} value={i + 1}>第 {String(i + 1).padStart(2, '0')} 组 · 种子 {data?.group === i + 1 ? data.seed : ''}</option>)}</Select>
        <Select value={truth} onChange={e => { setTruth(e.target.value); setPage(1) }} aria-label="真伪筛选"><option value="">全部真伪</option><option value="REAL">REAL</option><option value="DECOY">DECOY 诱饵</option></Select>
        <Select value={disposal} onChange={e => { setDisposal(e.target.value); setPage(1) }} aria-label="处置筛选"><option value="">全部处置</option><option value="CONFIRMED">CONFIRMED 确证</option><option value="SUSPECTED">SUSPECTED 疑似</option><option value="UNKNOWN">UNKNOWN 未知</option></Select>
        <Select value={action} onChange={e => { setAction(e.target.value); setPage(1) }} aria-label="动作筛选"><option value="">全部动作</option><option value="SPRAY_UP">SPRAY_UP</option><option value="STOP">STOP</option><option value="RECHECK">RECHECK</option></Select>
        <Button size="sm" variant="ghost" onClick={resetFilters}>重置</Button>
      </div>
      <div className="event-group-strip">
        <span>事件组</span>
        <div>{Array.from({ length: 30 }, (_, i) => <button key={i} className={group === i + 1 ? 'active' : ''} onClick={() => chooseGroup(i + 1)}>{i + 1}</button>)}</div>
        {data?.group_info && <span className="group-hash" title={data.group_info.sha256}>SHA-256 {data.group_info.sha256.slice(0, 12)}… · {data.group_info.event_count} 条</span>}
      </div>
      <div className="table-wrap">
        <table className="data-table event-table">
          <thead><tr><th>事件 / 树 ID</th><th>类别</th><th>严重度</th><th>真伪</th><th>处置</th><th>v1 动作</th><th>坐标（局部）</th><th>平台复核</th></tr></thead>
          <tbody>{data?.items?.map(event => {
            const Icon = categoryIcons[event.category] || HelpCircle
            return <tr key={event.event_id} className="clickable" onClick={() => openEvent(event)}>
              <td><div className="event-id-cell"><span className={`event-cat-icon small tone-${categoryTones[event.category]}`}><Icon size={15} /></span><div><strong>{event.event_id}</strong><span>{event.tree_id || '未绑定单株'}</span></div></div></td>
              <td>{categoryLabels[event.category] || event.category}</td>
              <td><span className={`severity severity-${event.severity}`}>{event.severity}</span><span className="table-secondary">/ 5</span></td>
              <td><StatusBadge tone={event.truth_label === 'REAL' ? 'green' : 'orange'}>{truthLabels[event.truth_label]}</StatusBadge></td>
              <td>{disposalLabels[event.disposal] || event.disposal}</td>
              <td><StatusBadge tone={actionTones[event.action] || 'neutral'}>{actionLabels[event.action] || event.action}</StatusBadge></td>
              <td><span className="mono small">{event.x.toFixed(1)}, {event.y.toFixed(1)}, {event.z.toFixed(1)}</span></td>
              <td>{event.platform_review ? <StatusBadge tone={event.platform_review.status === 'IGNORED' ? 'neutral' : 'blue'}>{event.platform_review.status === 'IGNORED' ? '已忽略' : '已复核'}</StatusBadge> : <span className="muted">未复核</span>}</td>
            </tr>
          })}</tbody>
        </table>
        {loading && <div className="table-loading">正在读取事件…</div>}
        {!loading && !data?.items?.length && <EmptyState title="没有符合筛选条件的事件" action={<Button onClick={resetFilters}>清除筛选</Button>} />}
      </div>
      {data && <div className="table-footer"><Select value={pageSize} onChange={e => { setPageSize(Number(e.target.value)); setPage(1) }} className="page-size-select" aria-label="每页条数"><option value={12}>12 条/页</option><option value={25}>25 条/页</option><option value={50}>50 条/页</option></Select><Pagination page={page} pageSize={pageSize} total={data.filtered_total} onPage={setPage} /></div>}
    </Panel>

    <Drawer open={!!selected} onClose={() => setSelected(null)} title={selected?.event_id} subtitle={selected?.tree_id || '未绑定单株'} width={570} footer={canWrite ? <>
      <Button icon={RotateCcw} disabled={savingReview || !selected?.platform_review} onClick={() => review('REOPENED')}>清除复核</Button>
      <Button variant="primary" icon={Check} loading={savingReview} onClick={() => review('REVIEWED')}>保存复核</Button>
    </> : <span className="field-hint">只读查看者不能修改复核状态与备注</span>}>
      {selected && <div className="drawer-sections">
        <div className="detail-status-row"><StatusBadge tone={categoryTones[selected.category]}>{categoryLabels[selected.category]}</StatusBadge><StatusBadge tone={selected.truth_label === 'REAL' ? 'green' : 'orange'}>{truthLabels[selected.truth_label]}</StatusBadge><StatusBadge tone={actionTones[selected.action]}>{actionLabels[selected.action]}</StatusBadge></div>
        <KeyValue columns={2} items={[
          { label: '严重度', value: `${selected.severity} / 5` }, { label: '原处置', value: disposalLabels[selected.disposal] },
          { label: '原状态', value: selected.status }, { label: '触发半径', value: `${selected.trigger_radius_m} m` },
          { label: '坐标 X', value: selected.x }, { label: '坐标 Y', value: selected.y },
          { label: '坐标 Z', value: selected.z }, { label: '触发窗口', value: selected.trigger_window },
        ]} />
        <Notice tone="warning" title="坐标未配准">x/y/z 是旧事件生成器的局部/高程口径，不能直接当作新 DEM、UTM、ENU 或真实树位。即使 tree_id 相同，也不代表空间位置已匹配。</Notice>
        <section className="detail-section"><h3>证据索引</h3><code className="block-code">{selected.evidence_img}</code><p className="section-description">该路径来自生成事件，不代表图片存在。实拍图必须另行采集、授权和标注；仿真图也不能冒充实拍。</p><div className="evidence-placeholder"><ShieldQuestion size={26} /><span>暂无已核验的实拍证据图</span></div></section>
        <section className="detail-section"><h3>平台人工复核</h3><Field label="复核备注"><Textarea rows={4} disabled={!canWrite} value={reviewNote} onChange={e => setReviewNote(e.target.value)} placeholder={canWrite ? '例如：需核对树位与原图；本备注不会改写事件 truth/action。' : '只读角色不能修改复核备注。'} /></Field>{selected.platform_review && <p className="field-hint">上次复核：{selected.platform_review.reviewed_at} · {selected.platform_review.status}{selected.platform_review.username ? ` · ${selected.platform_review.username}` : ''}</p>}</section>
      </div>}
    </Drawer>

    <Modal open={testOpen} onClose={() => setTestOpen(false)} title="处方规则试算" description="直接调用源码/events/prescription.py；只计算，不生成喷施执行记录" width={620} footer={<><Button onClick={() => setTestOpen(false)}>关闭</Button><Button variant="primary" form="rx-form" type="submit" loading={testing}>计算处方</Button></>}>
      <form id="rx-form" className="form-grid" onSubmit={runTest}>
        <Field label="处置状态"><Select value={testForm.disposal} onChange={e => setTestForm({ ...testForm, disposal: e.target.value })}><option value="CONFIRMED">CONFIRMED 确证</option><option value="SUSPECTED">SUSPECTED 疑似</option><option value="UNKNOWN">UNKNOWN 未知</option></Select></Field>
        <Field label="真伪标签"><Select value={testForm.truth_label} onChange={e => setTestForm({ ...testForm, truth_label: e.target.value })}><option value="REAL">REAL</option><option value="DECOY">DECOY</option></Select></Field>
        <Field label="严重度 1–5"><Input type="number" min="1" max="5" required value={testForm.severity} onChange={e => setTestForm({ ...testForm, severity: Number(e.target.value) })} /></Field>
        <Field label="策略版本"><Select value={testForm.policy} onChange={e => setTestForm({ ...testForm, policy: e.target.value })}><option value="suspected_spray15">suspected_spray15（新默认）</option><option value="v1_recheck">v1_recheck（旧归档）</option></Select></Field>
      </form>
      {testResult && <div className="rx-result">
        <div><span>动作</span><strong>{testResult.action}</strong></div>
        <div><span>剂量因子</span><strong>{testResult.dose_factor === null ? 'None（不自动喷施）' : testResult.dose_factor.toFixed(2)}</strong></div>
        <div><span>需要复检</span><strong>{testResult.requires_recheck ? '是' : '否'}</strong></div>
        <p>{testResult.notice}</p>
      </div>}
    </Modal>
  </div>
)
}
