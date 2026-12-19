import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  BarChart3, CheckCircle2, Download, FileArchive, FileText,
  FlaskConical, FolderOpen, History, LoaderCircle, LockKeyhole, Radio, RefreshCw,
  ShieldAlert, ShieldCheck, Upload,
} from 'lucide-react'
import { api, useApp, formatDate } from '../store.jsx'
import {
  Button, EmptyState, Field, Input, KeyValue, Notice, PageHeader, Panel, StatusBadge,
} from '../components/UI.jsx'
import TrajectoryReplay from '../components/TrajectoryReplay.jsx'
import {
  experimentModeBadge, experimentModeTone, isHistoricalReplayExperiment,
} from '../runtimeMode.js'
import { formatBytes, formatMetricValue, finiteNumber } from '../experimentReplay.js'

const STANDARD_CODES = new Set(['COV', 'DEP', 'SEP', 'DLY', 'TIM'])

function itemKey(item) {
  return `${item.task_id}/${item.run_id}`
}

function sourceLabel(source) {
  if (!source) return '—'
  const type = source.type === 'zip_upload' ? 'ZIP 上传'
    : source.type === 'server_directory' ? '服务器目录'
      : source.type === 'archive' ? '归档目录' : (source.type || '未知来源')
  return source.ref ? `${type} · ${source.ref}` : type
}

function ExperimentCard({ item, active, onSelect }) {
  const historical = isHistoricalReplayExperiment(item)
  const metrics = Array.isArray(item.metrics) ? item.metrics : []
  return <button
    type="button"
    className={`experiment-card ${active ? 'active' : ''} ${historical ? 'is-historical' : ''}`}
    onClick={onSelect}
    data-testid="experiment-card"
    data-run-id={item.run_id}
    data-execution-mode={item.execution_mode || ''}
  >
    <div className="experiment-card-top">
      <StatusBadge tone={experimentModeTone(item.execution_mode)}>{experimentModeBadge(item.execution_mode)}</StatusBadge>
      <StatusBadge tone={item.validation?.ok ? 'green' : 'red'}>
        {item.validation?.ok ? '校验通过' : '校验失败'}
      </StatusBadge>
    </div>
    <strong className="experiment-card-title">{item.display_label}</strong>
    <div className="experiment-card-params">
      <span>task_id <b>{item.task_id}</b></span>
      <span>run_id <b>{item.run_id}</b></span>
      <span>algorithm <b>{item.algorithm || '—'}</b></span>
      <span>seed <b>{item.random_seed ?? '—'}</b></span>
      <span>scene <b>{item.scene_version || '—'}</b></span>
      <span>uav <b>{item.uav_count ?? '—'}</b> · tree <b>{item.tree_count ?? '—'}</b></span>
    </div>
    <div className="experiment-card-metrics">
      {metrics.slice(0, 3).map(metric => <span key={metric.code}>
        <b>{metric.code}</b> {formatMetricValue(metric.value, metric.unit)}
      </span>)}
      {item.metrics_count > 3 && <span>+{item.metrics_count - 3}</span>}
      {!item.metrics_count && <span>无指标</span>}
    </div>
    <div className="experiment-card-source">
      <span>来源：{sourceLabel(item.source)}</span>
      <span>{item.source?.imported_at ? formatDate(item.source.imported_at) : (item.created_at ? formatDate(item.created_at) : '—')}</span>
    </div>
  </button>
}

function ExperimentDetail({ detail }) {
  const mode = detail.execution_mode
  const historical = isHistoricalReplayExperiment(detail)
  const validation = detail.validation || {}
  const environment = detail.environment || {}
  const metrics = Array.isArray(detail.metrics) ? detail.metrics : []
  const trajectoriesDoc = detail.trajectories || {}
  const eventsDoc = detail.events_document || {}
  const degradedToCpu = environment.degraded_to_cpu === true
    || detail.metrics_document?.degraded_to_cpu === true
  const fileEntries = [
    { path: 'task.json', bytes: null, sha256: null },
    ...(Array.isArray(detail.files) ? detail.files : []),
  ]
  const downloadUrl = name => `/api/experiments/${encodeURIComponent(detail.task_id)}/${encodeURIComponent(detail.run_id)}/download/${name}`

  return <div className="experiment-detail" data-testid="experiment-detail" data-run-id={detail.run_id} data-execution-mode={mode || ''}>
    <div className="experiment-detail-head">
      <div>
        <div className="experiment-detail-badges">
          <StatusBadge tone={experimentModeTone(mode)}>{experimentModeBadge(mode)}</StatusBadge>
          <StatusBadge tone={validation.ok ? 'green' : 'red'}>{validation.ok ? '校验通过' : '校验失败'}</StatusBadge>
          {degradedToCpu && <StatusBadge tone="orange">CPU 降级</StatusBadge>}
          <StatusBadge tone="neutral">{detail.status || '—'}</StatusBadge>
        </div>
        <h2>{detail.display_label}</h2>
        <p className="experiment-detail-sub">
          {detail.task_type || '—'} · {detail.algorithm || '—'} · seed {detail.random_seed ?? '—'} · {detail.scene_version || '—'}
        </p>
      </div>
    </div>

    {mode === 'historical_replay' ? <div className="replay-banner is-historical" data-testid="replay-banner">
      <History size={21} />
      <div>
        <strong>历史回放（非实时/只读）</strong>
        <span>{detail.replay_notice || '历史回放仅回放已归档记录，非实时，只读，不下发控制指令。'}</span>
        <small>回放来源：{detail.replay_source || '—'} · run_id：{detail.run_id} · 记录时间：{detail.created_at || '—'}</small>
      </div>
    </div> : mode === 'offline_experiment' ? <div className="replay-banner is-offline" data-testid="replay-banner">
      <FlaskConical size={21} />
      <div>
        <strong>离线实验（非实时）</strong>
        <span>批处理结果只读展示，不代表实时仿真或实机飞行。{degradedToCpu ? ' 未检测到可用 GPU，已按 CPU 降级执行并记录。' : ''}</span>
        <small>设备：{environment.device || '—'} · Python：{environment.python_version || '—'} · 记录时间：{detail.created_at || '—'}</small>
      </div>
    </div> : <div className="replay-banner is-archived" data-testid="replay-banner">
      <Radio size={21} />
      <div>
        <strong>实时仿真记录（归档只读）</strong>
        <span>来自已归档实验结果，仅用于追溯；不代表当前实时遥测，不冒充实时链路。</span>
        <small>run_id：{detail.run_id} · 记录时间：{detail.created_at || '—'}</small>
      </div>
    </div>}

    <div className="experiment-detail-grid">
      <div className="experiment-detail-main">
        <Panel
          title="轨迹回放"
          subtitle={`${trajectoriesDoc.coordinate_frame || '—'} · ${trajectoriesDoc.unit || 'm'}`}
          action={<StatusBadge tone={historical ? 'orange' : 'blue'}>{historical ? '历史回放（非实时）' : '只读回放'}</StatusBadge>}
        >
          <TrajectoryReplay
            trajectories={trajectoriesDoc.trajectories || []}
            events={eventsDoc.events || []}
            coordinateFrame={trajectoriesDoc.coordinate_frame}
            unit={trajectoriesDoc.unit}
            note={trajectoriesDoc.note}
          />
        </Panel>

        <Panel
          title="实验指标"
          subtitle={`${metrics.length} 项；COV/DEP/SEP/DLY/TIM 可映射平台 metric_result，其余保留在结果文件`}
          action={degradedToCpu ? <StatusBadge tone="orange">CPU 降级运行</StatusBadge> : <StatusBadge tone="blue">{environment.device || '设备未注明'}</StatusBadge>}
          flush
        >
          {metrics.length ? <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr><th>代码</th><th>指标</th><th>数值</th><th>目标</th><th>通过</th><th>范围</th><th>说明</th></tr>
              </thead>
              <tbody>
                {metrics.map(metric => <tr key={metric.code}>
                  <td>
                    <strong className="mono">{metric.code}</strong>
                    {STANDARD_CODES.has(metric.code) && <span className="standard-metric-tag">标准</span>}
                  </td>
                  <td>{metric.name}</td>
                  <td><strong>{formatMetricValue(metric.value, metric.unit)}</strong></td>
                  <td>{finiteNumber(metric.target) ? formatMetricValue(metric.target, metric.unit) : '—'}</td>
                  <td>{metric.pass === true ? <StatusBadge tone="green">通过</StatusBadge>
                    : metric.pass === false ? <StatusBadge tone="red">未通过</StatusBadge> : '—'}</td>
                  <td><span className="scope-text">{metric.scope || '—'}</span></td>
                  <td><span className="scope-text">{metric.note || '—'}</span></td>
                </tr>)}
              </tbody>
            </table>
          </div> : <EmptyState compact icon={BarChart3} title="该实验没有指标记录" description="metrics.json 的 metrics 数组为空；不补造数值。" />}
        </Panel>

        <Panel
          title="运行日志"
          subtitle="experiment.log（只读）"
          action={<a className="source-link" href={downloadUrl('experiment.log')} target="_blank" rel="noreferrer"><Download size={13} />下载日志</a>}
        >
          {detail.log ? <pre className="experiment-log">{detail.log}</pre>
            : <EmptyState compact icon={FileText} title="日志缺失" description="experiment.log 不存在或无法读取。" />}
        </Panel>
      </div>

      <aside className="experiment-detail-side">
        <Panel title="任务参数与来源" subtitle="参数、版本与来源可追溯">
          <KeyValue columns={1} items={[
            { label: 'task_id', value: <span className="mono small break-all">{detail.task_id}</span> },
            { label: 'run_id', value: <span className="mono small break-all">{detail.run_id}</span> },
            { label: 'task_type', value: detail.task_type || '—' },
            { label: 'algorithm', value: detail.algorithm || '—' },
            { label: 'random_seed', value: detail.random_seed ?? '—' },
            { label: 'scene_version', value: detail.scene_version || '—' },
            { label: 'uav_count / tree_count', value: `${detail.uav_count ?? '—'} / ${detail.tree_count ?? '—'}` },
            { label: '数据范围', value: detail.data_scope || '—' },
            { label: '记录时间', value: detail.created_at || '—' },
            { label: '执行环境', value: `${environment.platform || '—'} · ${environment.device || '—'} · GPU ${environment.gpu_available ? '可用' : '不可用'}` },
            { label: 'CPU 降级', value: degradedToCpu ? '是（无可用 GPU，自动降级）' : '否' },
            { label: '来源类型', value: sourceLabel(detail.source) },
            { label: '导入时间', value: detail.source?.imported_at || '—' },
            { label: '导入用户', value: detail.source?.imported_by || '—' },
            { label: '归档路径', value: <span className="mono small break-all">{detail.archive_path}</span> },
          ]} />
          {detail.task_notes && <p className="experiment-note">{detail.task_notes}</p>}
          {detail.manifest_notes && <p className="experiment-note">{detail.manifest_notes}</p>}
        </Panel>

        <Panel
          title="校验与文件哈希"
          subtitle={`validate_experiment.py · 登记文件 ${validation.files_checked ?? detail.files?.length ?? '—'} 个`}
        >
          {validation.ok
            ? <div className="validation-ok"><ShieldCheck size={16} />校验通过，可按 SHA-256 追溯</div>
            : <div className="validation-fail"><ShieldAlert size={16} />校验未通过</div>}
          {validation.errors?.length > 0 && <ul className="import-error-list">
            {validation.errors.map((message, index) => <li key={index}>{message}</li>)}
          </ul>}
          {validation.warnings?.length > 0 && <details className="validation-warnings">
            <summary>警告 {validation.warnings.length} 条</summary>
            <ul>{validation.warnings.map((message, index) => <li key={index}>{message}</li>)}</ul>
          </details>}
          <div className="experiment-files">
            <div className="experiment-files-head"><span>文件</span><span>大小 / SHA-256</span></div>
            {fileEntries.map(entry => <div className="experiment-file-row" key={entry.path}>
              <a href={downloadUrl(entry.path)} target="_blank" rel="noreferrer">
                {entry.path}
              </a>
              <span title={entry.sha256 || ''}>
                {entry.bytes != null ? formatBytes(entry.bytes) : '—'}
                {entry.sha256 ? ` · ${entry.sha256.slice(0, 12)}…` : ''}
              </span>
            </div>)}
          </div>
          {detail.checkpoint_present && <p className="experiment-note"><CheckCircle2 size={13} />含可选 checkpoint/ 目录</p>}
        </Panel>
      </aside>
    </div>
  </div>
}

export default function Experiments() {
  const { canWrite, toast, runtimeMode, runtimeModes } = useApp()
  const location = useLocation()
  const navigate = useNavigate()
  const [items, setItems] = useState([])
  const [listLoading, setListLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [filterMode, setFilterMode] = useState('all')
  const [selectedKey, setSelectedKey] = useState('')
  const [detail, setDetail] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState('')
  const [importMode, setImportMode] = useState('directory')
  const [sourcePath, setSourcePath] = useState('')
  const [zipFile, setZipFile] = useState(null)
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState('')
  const [importErrors, setImportErrors] = useState([])
  const [importResult, setImportResult] = useState(null)

  const loadList = useCallback(async () => {
    setListLoading(true)
    setListError('')
    try {
      const payload = await api('/api/experiments')
      setItems(Array.isArray(payload.items) ? payload.items : [])
    } catch (error) {
      setListError(error.message || '实验列表读取失败')
    } finally {
      setListLoading(false)
    }
  }, [])

  useEffect(() => { loadList() }, [loadList])

  const filteredItems = useMemo(() => (
    filterMode === 'all' ? items : items.filter(item => item.execution_mode === filterMode)
  ), [items, filterMode])

  useEffect(() => {
    if (!items.length) {
      setSelectedKey('')
      return
    }
    const params = new URLSearchParams(location.search)
    const wantTask = params.get('task')
    const wantRun = params.get('run')
    if (wantTask && wantRun) {
      const found = items.find(item => item.task_id === wantTask && item.run_id === wantRun)
      if (found) {
        const nextKey = itemKey(found)
        setSelectedKey(previous => (previous === nextKey ? previous : nextKey))
        return
      }
    }
    if (selectedKey && items.some(item => itemKey(item) === selectedKey)) return
    const preferred = items.find(item => item.execution_mode === runtimeMode) || items[0]
    setSelectedKey(itemKey(preferred))
  }, [items, location.search, runtimeMode, selectedKey])

  useEffect(() => {
    if (!selectedKey) {
      setDetail(null)
      return undefined
    }
    const [taskId, runId] = selectedKey.split('/')
    let active = true
    setDetailLoading(true)
    setDetailError('')
    api(`/api/experiments/${encodeURIComponent(taskId)}/${encodeURIComponent(runId)}`)
      .then(payload => { if (active) setDetail(payload) })
      .catch(error => {
        if (active) {
          setDetailError(error.message || '实验详情读取失败')
          setDetail(null)
        }
      })
      .finally(() => { if (active) setDetailLoading(false) })
    return () => { active = false }
  }, [selectedKey])

  const submitImport = async event => {
    event.preventDefault()
    setImporting(true)
    setImportError('')
    setImportErrors([])
    setImportResult(null)
    try {
      let payload
      if (importMode === 'zip') {
        if (!zipFile) throw new Error('请选择 .zip 实验包')
        const form = new FormData()
        form.append('file', zipFile)
        payload = await api('/api/experiments/import', { method: 'POST', body: form })
      } else {
        if (!sourcePath.trim()) throw new Error('请输入服务器上的实验包目录')
        payload = await api('/api/experiments/import', {
          method: 'POST',
          body: { source_path: sourcePath.trim() },
        })
      }
      setImportResult(payload)
      toast(`实验已导入：${payload.experiment?.task_id || ''}`)
      await loadList()
      if (payload.experiment) {
        setSelectedKey(`${payload.experiment.task_id}/${payload.experiment.run_id}`)
      }
    } catch (error) {
      setImportError(error.message || '导入失败')
      const errors = error.payload?.errors || error.payload?.validation?.errors
      setImportErrors(Array.isArray(errors) ? errors : [])
    } finally {
      setImporting(false)
    }
  }

  const historicalCount = items.filter(item => isHistoricalReplayExperiment(item)).length
  const offlineCount = items.filter(item => item.execution_mode === 'offline_experiment').length
  const compute = runtimeModes?.compute_node

  return <div className="page experiments-page">
    <PageHeader
      eyebrow="EXPERIMENTS / 历史回放与离线实验"
      title="实验与回放"
      description="统一实验格式校验后归档；列表展示任务参数、指标、校验状态与来源，历史回放强制标注“历史回放（非实时）”，与实时仿真分离。"
      actions={<>
        <StatusBadge tone={runtimeMode === 'realtime_simulation' && compute && !compute.reachable ? 'orange' : 'blue'} dot>
          {runtimeMode === 'realtime_simulation' && compute && !compute.reachable
            ? '实时计算节点不可达 · 仅展示只读证据'
            : `${items.length} 条实验 · 回放 ${historicalCount} / 离线 ${offlineCount}`}
        </StatusBadge>
        <Button icon={RefreshCw} onClick={loadList} loading={listLoading}>刷新列表</Button>
      </>}
    />

    {runtimeMode === 'realtime_simulation' && compute && !compute.reachable && <Notice tone="warning" title="计算节点不可达，实时仿真不可用">
      {compute.notice} 本页仍可只读查看已归档的历史回放与离线实验；不生成任何假遥测或空白占位。
    </Notice>}

    <div className="experiment-layout">
      <aside className="experiment-side">
        <Panel title="导入实验结果" subtitle="服务端复用 validate_experiment.py 校验后落盘归档">
          {canWrite ? <form className="experiment-import-form" onSubmit={submitImport}>
            <div className="import-mode-switch">
              <button type="button" className={importMode === 'directory' ? 'active' : ''}
                onClick={() => setImportMode('directory')}><FolderOpen size={14} />服务器目录</button>
              <button type="button" className={importMode === 'zip' ? 'active' : ''}
                onClick={() => setImportMode('zip')}><FileArchive size={14} />上传压缩包</button>
            </div>
            {importMode === 'directory' ? <Field
              label="服务器上的实验包目录"
              required
              hint="需含 task.json 与 manifest.json / metrics.json / trajectories.json / events.json / experiment.log，或 task.json + result/ 布局"
            >
              <Input
                value={sourcePath}
                onChange={event => setSourcePath(event.target.value)}
                placeholder="例如 源码/results/incoming/TASK-20261220-PLANNING-001"
                aria-label="服务器实验包目录"
              />
            </Field> : <Field
              label="选择 .zip 实验包"
              required
              hint="根目录含 task.json 与结果文件；拒绝路径穿越与符号链接，压缩包上限 64 MB"
            >
              <input
                className="input import-file-input"
                type="file"
                accept=".zip,application/zip"
                onChange={event => setZipFile(event.target.files?.[0] || null)}
                aria-label="选择 zip 实验包"
              />
            </Field>}
            <div className="import-actions">
              <Button variant="primary" type="submit" icon={Upload} loading={importing}>校验并导入</Button>
              <span className="import-hint">校验失败会返回具体原因，不写入归档。</span>
            </div>
          </form> : <Notice tone="info" title="当前账号为只读查看者">
            可查看已导入实验与轨迹回放；导入实验需要编辑成员或管理员权限。
          </Notice>}

          {importError && <Notice tone="error" title="导入失败">
            <p>{importError}</p>
            {importErrors.length > 0 && <ul className="import-error-list">
              {importErrors.map((message, index) => <li key={index}>{message}</li>)}
            </ul>}
          </Notice>}
          {importResult && <Notice tone="info" title="导入成功">
            <p>{importResult.experiment?.task_id} / {importResult.experiment?.run_id}
              {importResult.replaced ? '（已覆盖同 run_id 归档）' : ''}</p>
            <p>校验状态：{importResult.experiment?.validation?.ok ? '通过' : '失败'} · 来源：{sourceLabel(importResult.experiment?.source)}</p>
          </Notice>}
        </Panel>

        <Panel
          title="实验列表"
          subtitle={`共 ${items.length} 条归档实验`}
          flush
          action={<div className="experiment-filter">
            {[['all', '全部'], ['offline_experiment', '离线实验'], ['historical_replay', '历史回放']].map(([id, label]) => (
              <button key={id} type="button" className={filterMode === id ? 'active' : ''}
                onClick={() => setFilterMode(id)}>{label}</button>
            ))}
          </div>}
        >
          {listError ? <div className="experiment-list-state">
            <Notice tone="error" title="实验列表读取失败">{listError}</Notice>
            <Button onClick={loadList} icon={RefreshCw}>重试</Button>
          </div> : listLoading && !items.length ? <div className="experiment-list-state">
            <LoaderCircle size={20} className="spin" /><span>正在读取归档实验…</span>
          </div> : !filteredItems.length ? <EmptyState
            compact
            icon={FlaskConical}
            title={items.length ? '该筛选下没有实验' : '暂无已导入实验'}
            description={items.length ? '切换到“全部”或导入对应运行模式的结果包。'
              : '在服务器目录放置符合统一格式的实验包，或上传 zip 压缩包；服务端校验通过后才会落盘并出现在这里。'}
          /> : <div className="experiment-list">
            {filteredItems.map(item => <ExperimentCard
              key={itemKey(item)}
              item={item}
              active={itemKey(item) === selectedKey}
              onSelect={() => setSelectedKey(itemKey(item))}
            />)}
          </div>}
        </Panel>
      </aside>

      <section className="experiment-main">
        {detailLoading && !detail ? <div className="experiment-detail-loading">
          <LoaderCircle size={22} className="spin" /><span>正在读取实验详情…</span>
        </div> : detailError ? <Notice tone="error" title="实验详情读取失败">
          {detailError}
          <div className="page-actions"><Button onClick={() => setSelectedKey('')}>返回列表</Button></div>
        </Notice> : detail ? <ExperimentDetail detail={detail} /> : <EmptyState
          icon={FlaskConical}
          title="选择一条实验查看回放与指标"
          description="导入成功后会自动选中；也可以从左侧列表选择。历史回放会强制显示“历史回放（非实时/只读）”标注。"
          action={<Button icon={LockKeyhole} onClick={() => navigate('/evaluation')}>查看对照实验说明</Button>}
        />}
      </section>
    </div>
  </div>
}
