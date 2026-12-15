import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  KeyRound, Pencil, RefreshCw, ScrollText, Search, ShieldCheck,
  UserPlus, UsersRound,
} from 'lucide-react'
import { api, formatDate, roleLabels, useApp } from '../store.jsx'
import {
  Button, EmptyState, Field, Input, Modal, Notice, PageHeader, Panel,
  Select, StatusBadge,
} from '../components/UI.jsx'
import { GuardedToggle, SortableHeader } from '../components/DawnControls.jsx'

const emptyCreate = { username: '', display_name: '', role: 'EDITOR', password: '', confirm: '' }
const emptyReset = { new_password: '', confirm: '' }

const auditActionLabels = {
  AUTH_LOGIN: '登录', AUTH_LOGOUT: '退出', AUTH_PASSWORD_CHANGE: '修改自己的密码',
  USER_CREATE: '创建用户', USER_UPDATE: '更新用户', USER_PASSWORD_RESET: '重置密码',
  DEVICE_CREATE: '登记设备', EVENT_REVIEW: '事件复核', MISSION_CREATE: '创建任务', ROUTE_CREATE: '保存航线',
}

function fullTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).format(date)
}

export default function Users() {
  const { user: currentUser, toast, checkSession } = useApp()
  const [tab, setTab] = useState('users')
  const [users, setUsers] = useState([])
  const [audit, setAudit] = useState([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [query, setQuery] = useState('')
  const [roleFilter, setRoleFilter] = useState('all')
  const [sort, setSort] = useState({ column: 'id', direction: 'asc' })
  const [createOpen, setCreateOpen] = useState(false)
  const [createForm, setCreateForm] = useState(emptyCreate)
  const [createError, setCreateError] = useState('')
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState(null)
  const [editForm, setEditForm] = useState({ display_name: '', role: 'VIEWER', is_active: true })
  const [editError, setEditError] = useState('')
  const [resetTarget, setResetTarget] = useState(null)
  const [resetForm, setResetForm] = useState(emptyReset)
  const [resetError, setResetError] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const [userResult, auditResult] = await Promise.all([
        api('/api/users'),
        api('/api/audit?limit=100'),
      ])
      setUsers(userResult.items || [])
      setAudit(auditResult.items || [])
    } catch (error) {
      setLoadError(error.message)
      toast(error.message, 'error')
    } finally {
      setLoading(false)
    }
  }, [toast])

  useEffect(() => { load() }, [load])

  const filteredUsers = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    const result = users.filter(item => {
      const matchesKeyword = !keyword || `${item.username} ${item.display_name}`.toLowerCase().includes(keyword)
      return matchesKeyword && (roleFilter === 'all' || item.role === roleFilter)
    })
    if (!sort) return result
    const value = item => {
      if (sort.column === 'user') return `${item.display_name} ${item.username}`.toLowerCase()
      if (sort.column === 'role') return item.role
      if (sort.column === 'last_login') return item.last_login_at || ''
      return item.id
    }
    return [...result].sort((a, b) => {
      const left = value(a), right = value(b)
      return ((left > right ? 1 : left < right ? -1 : 0)) * (sort.direction === 'asc' ? 1 : -1)
    })
  }, [users, query, roleFilter, sort])

  const cycleSort = column => {
    setSort(previous => {
      if (previous?.column !== column) return { column, direction: 'asc' }
      if (previous.direction === 'asc') return { column, direction: 'desc' }
      return null
    })
  }

  const toggleActive = async item => {
    setSaving(true)
    try {
      const result = await api(`/api/users/${item.id}/update`, {
        method: 'POST', body: { is_active: !item.is_active },
      })
      if (item.id === currentUser?.id && !result.user.is_active) {
        await checkSession()
        return
      }
      toast(result.user.is_active ? '账号已启用' : '账号已停用，现有会话已撤销')
      await load()
    } catch (error) { toast(error.message, 'error') }
    finally { setSaving(false) }
  }

  const openCreate = () => {
    setCreateForm(emptyCreate)
    setCreateError('')
    setCreateOpen(true)
  }

  const createUser = async event => {
    event.preventDefault()
    if (createForm.password !== createForm.confirm) {
      setCreateError('两次输入的密码不一致')
      return
    }
    setSaving(true)
    setCreateError('')
    try {
      await api('/api/users', {
        method: 'POST',
        body: {
          username: createForm.username.trim(),
          display_name: createForm.display_name.trim(),
          role: createForm.role,
          password: createForm.password,
        },
      })
      toast('用户已创建')
      setCreateOpen(false)
      await load()
    } catch (error) {
      setCreateError(error.message)
    } finally {
      setSaving(false)
    }
  }

  const openEdit = item => {
    setEditing(item)
    setEditForm({ display_name: item.display_name || '', role: item.role, is_active: item.is_active })
    setEditError('')
  }

  const saveUser = async event => {
    event.preventDefault()
    setSaving(true)
    setEditError('')
    try {
      await api(`/api/users/${editing.id}/update`, { method: 'POST', body: editForm })
      const changedSelf = editing.id === currentUser?.id
      toast('用户信息已更新；停用账号会立即撤销其会话')
      setEditing(null)
      if (changedSelf) {
        const sessionUser = await checkSession()
        if (!sessionUser || sessionUser.role !== 'ADMIN') return
      }
      await load()
    } catch (error) {
      setEditError(error.message)
    } finally {
      setSaving(false)
    }
  }

  const openReset = item => {
    setResetTarget(item)
    setResetForm(emptyReset)
    setResetError('')
  }

  const resetPassword = async event => {
    event.preventDefault()
    if (resetForm.new_password !== resetForm.confirm) {
      setResetError('两次输入的新密码不一致')
      return
    }
    setSaving(true)
    setResetError('')
    try {
      await api(`/api/users/${resetTarget.id}/reset-password`, {
        method: 'POST', body: { new_password: resetForm.new_password },
      })
      const resetSelf = resetTarget.id === currentUser?.id
      toast('密码已重置，该用户的现有会话已退出')
      setResetTarget(null)
      if (resetSelf) {
        await checkSession()
        return
      }
      await load()
    } catch (error) {
      setResetError(error.message)
    } finally {
      setSaving(false)
    }
  }

  const activeCount = users.filter(item => item.is_active).length
  const adminCount = users.filter(item => item.is_active && item.role === 'ADMIN').length

  return <div className="page">
    <PageHeader
      eyebrow="IDENTITY & AUDIT"
      title="用户与审计"
      description="管理员统一维护账号、全局角色和启用状态；所有用户共享同一地块与业务数据，不做按地块隔离。"
      actions={<>
        <Button icon={RefreshCw} loading={loading} onClick={load}>刷新</Button>
        <Button variant="primary" icon={UserPlus} onClick={openCreate}>新建用户</Button>
      </>}
    />
    <Notice tone="info" title="角色边界">
      查看者可读取和试算处方，但不能登记设备、创建任务、保存航线或复核事件；编辑成员拥有这些业务写权限；管理员额外管理用户与审计。停用或重置密码会撤销目标用户现有会话，最后一个有效管理员不能被降级或停用。
    </Notice>

    <div className="summary-tabs">
      <button className={tab === 'users' ? 'active' : ''} onClick={() => setTab('users')}><UsersRound size={15} />用户账号<span>{users.length}</span></button>
      <button className={tab === 'audit' ? 'active' : ''} onClick={() => setTab('audit')}><ScrollText size={15} />最近审计<span>{audit.length}</span></button>
    </div>

    {tab === 'users' && <>
      <div className="metric-strip compact-metrics user-metrics">
        <div className="metric-item"><div className="metric-label"><UsersRound size={15} />账号总数</div><div className="metric-value">{users.length}<span>个</span></div></div>
        <div className="metric-item"><div className="metric-label"><ShieldCheck size={15} />启用账号</div><div className="metric-value">{activeCount}<span>个</span></div></div>
        <div className="metric-item"><div className="metric-label"><KeyRound size={15} />有效管理员</div><div className="metric-value">{adminCount}<span>个</span></div></div>
      </div>
      <Panel flush>
        <div className="table-toolbar">
          <div className="search-input"><Search size={16} /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="搜索用户名或显示名称" /></div>
          <Select value={roleFilter} onChange={e => setRoleFilter(e.target.value)} aria-label="角色筛选">
            <option value="all">全部角色</option>
            {Object.entries(roleLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </Select>
          <span className="toolbar-count">{filteredUsers.length} 个账号</span>
        </div>
        <div className="table-wrap">
          <table className="data-table user-table">
            <thead><tr>
              <SortableHeader label="用户" column="user" sort={sort} onSort={cycleSort} />
              <SortableHeader label="角色" column="role" sort={sort} onSort={cycleSort} />
              <th>状态</th><th>创建时间</th>
              <SortableHeader label="最近登录" column="last_login" sort={sort} onSort={cycleSort} />
              <th>操作 / 启停保护</th>
            </tr></thead>
            <tbody>
              {filteredUsers.map(item => <tr key={item.id}>
                <td>
                  <div className="device-name-cell">
                    <span className="user-avatar">{(item.display_name || item.username).slice(0, 1).toUpperCase()}</span>
                    <div><strong>{item.display_name || '未设置显示名称'}{item.id === currentUser?.id && <em className="self-tag">当前账号</em>}</strong><span>@{item.username} · ID {item.id}</span></div>
                  </div>
                </td>
                <td><StatusBadge tone={item.role === 'ADMIN' ? 'green' : item.role === 'EDITOR' ? 'blue' : 'neutral'}>{roleLabels[item.role] || item.role}</StatusBadge></td>
                <td><StatusBadge tone={item.is_active ? 'green' : 'neutral'} dot>{item.is_active ? '已启用' : '已停用'}</StatusBadge></td>
                <td><span title={fullTime(item.created_at)}>{formatDate(item.created_at)}</span></td>
                <td><span title={fullTime(item.last_login_at)}>{formatDate(item.last_login_at)}</span></td>
                <td><div className="row-actions">
                  <Button size="xs" variant="ghost" icon={Pencil} onClick={() => openEdit(item)}>编辑</Button>
                  <Button size="xs" variant="ghost" icon={KeyRound} onClick={() => openReset(item)}>重置密码</Button>
                  <GuardedToggle checked={item.is_active} disabled={saving}
                    busy={saving} onChange={() => toggleActive(item)}
                    label={item.role === 'ADMIN' ? '停用管理员' : '停用账号'} />
                </div></td>
              </tr>)}
            </tbody>
          </table>
          {!loading && !filteredUsers.length && <EmptyState title="没有匹配的用户" description="调整搜索或角色筛选，或创建一个新账号。" action={<Button variant="primary" icon={UserPlus} onClick={openCreate}>新建用户</Button>} />}
          {loading && <div className="table-loading">正在读取用户…</div>}
        </div>
      </Panel>
    </>}

    {tab === 'audit' && <Panel flush>
      <div className="audit-head-note"><span>按时间倒序显示最近 {audit.length} 条，最多请求 100 条。</span><span>密码、会话令牌和 CSRF 令牌不会写入审计详情。</span></div>
      <div className="table-wrap">
        <table className="data-table audit-table">
          <thead><tr><th>时间</th><th>用户</th><th>动作</th><th>对象</th><th>结果</th><th>IP</th><th>详情</th></tr></thead>
          <tbody>
            {audit.map(item => <tr key={item.id}>
              <td><span className="mono small" title={fullTime(item.at)}>{fullTime(item.at)}</span></td>
              <td><strong className="table-primary">{item.username || `用户 #${item.user_id}`}</strong><span className="table-secondary">UID {item.user_id ?? '—'}</span></td>
              <td>{auditActionLabels[item.action] || item.action}</td>
              <td><span className="mono small">{[item.object_type, item.object_id].filter(value => value !== null && value !== undefined && value !== '').join(' / ') || '—'}</span></td>
              <td><StatusBadge tone={item.result === 'SUCCESS' ? 'green' : 'red'}>{item.result === 'SUCCESS' ? '成功' : item.result || '—'}</StatusBadge></td>
              <td><span className="mono small">{item.ip || '—'}</span></td>
              <td><code className="audit-detail">{item.detail ? JSON.stringify(item.detail) : '—'}</code></td>
            </tr>)}
          </tbody>
        </table>
        {!loading && !audit.length && <EmptyState icon={ScrollText} title="暂无审计记录" description="登录、用户管理和业务写操作会逐步记录在这里。" />}
        {loading && <div className="table-loading">正在读取审计…</div>}
      </div>
    </Panel>}

    {loadError && <Notice tone="error" title="用户或审计数据读取失败">{loadError}。请确认当前会话仍有效且账号具有 ADMIN 角色，然后重试。</Notice>}

    <Modal open={createOpen} onClose={() => setCreateOpen(false)} title="新建用户" description="初始密码通过安全渠道交给使用者；首次登录后建议自行修改" width={540} footer={<>
      <Button onClick={() => setCreateOpen(false)}>取消</Button>
      <Button variant="primary" form="create-user-form" type="submit" loading={saving}>创建账号</Button>
    </>}>
      <form id="create-user-form" className="form-grid" onSubmit={createUser}>
        {createError && <div className="span-2 login-error" role="alert">{createError}</div>}
        <Field label="用户名" required hint="3~64 位字母、数字、点、下划线或短横线。"><Input required minLength={3} maxLength={64} autoComplete="off" value={createForm.username} onChange={e => setCreateForm({ ...createForm, username: e.target.value })} placeholder="例如：editor01" /></Field>
        <Field label="显示名称" required><Input required maxLength={80} autoComplete="off" value={createForm.display_name} onChange={e => setCreateForm({ ...createForm, display_name: e.target.value })} placeholder="姓名或项目组称呼" /></Field>
        <Field label="全局角色" required className="span-2"><Select value={createForm.role} onChange={e => setCreateForm({ ...createForm, role: e.target.value })}>{Object.entries(roleLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select></Field>
        <Field label="初始密码" required hint="10~200 位，不要使用常见弱密码。"><Input required minLength={10} maxLength={200} type="password" autoComplete="new-password" value={createForm.password} onChange={e => setCreateForm({ ...createForm, password: e.target.value })} /></Field>
        <Field label="确认密码" required><Input required minLength={10} maxLength={200} type="password" autoComplete="new-password" value={createForm.confirm} onChange={e => setCreateForm({ ...createForm, confirm: e.target.value })} /></Field>
      </form>
    </Modal>

    <Modal open={!!editing} onClose={() => setEditing(null)} title="编辑用户" description={`@${editing?.username} · 修改角色或停用账号`} width={500} footer={<>
      <Button onClick={() => setEditing(null)}>取消</Button>
      <Button variant="primary" form="edit-user-form" type="submit" loading={saving}>保存修改</Button>
    </>}>
      <form id="edit-user-form" className="form-grid" onSubmit={saveUser}>
        {editError && <div className="span-2 login-error" role="alert">{editError}</div>}
        <Field label="显示名称" required className="span-2"><Input required maxLength={80} value={editForm.display_name} onChange={e => setEditForm({ ...editForm, display_name: e.target.value })} /></Field>
        <Field label="角色" required><Select value={editForm.role} onChange={e => setEditForm({ ...editForm, role: e.target.value })}>{Object.entries(roleLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select></Field>
        <Field label="账号状态" required><Select value={editForm.is_active ? 'active' : 'disabled'} onChange={e => setEditForm({ ...editForm, is_active: e.target.value === 'active' })}><option value="active">已启用</option><option value="disabled">已停用</option></Select></Field>
        {!editForm.is_active && <div className="span-2"><Notice tone="warning">停用后，该用户现有会话立即失效，且无法再次登录。历史复核与审计中的用户名仍会保留。</Notice></div>}
        {editing?.id === currentUser?.id && editForm.role !== 'ADMIN' && <div className="span-2"><Notice tone="warning">你正在修改自己的管理员角色；若这是最后一个有效管理员，后端会拒绝操作。</Notice></div>}
      </form>
    </Modal>

    <Modal open={!!resetTarget} onClose={() => setResetTarget(null)} title="重置用户密码" description={`为 @${resetTarget?.username} 设置新密码；保存后该用户现有会话立即退出`} width={480} footer={<>
      <Button onClick={() => setResetTarget(null)}>取消</Button>
      <Button variant="danger" form="reset-password-form" type="submit" loading={saving}>确认重置</Button>
    </>}>
      <form id="reset-password-form" className="form-grid" onSubmit={resetPassword}>
        {resetError && <div className="span-2 login-error" role="alert">{resetError}</div>}
        <Field label="新密码" required className="span-2" hint="10~200 位；请通过安全渠道交付，不要写入公开文档。"><Input required minLength={10} maxLength={200} type="password" autoComplete="new-password" value={resetForm.new_password} onChange={e => setResetForm({ ...resetForm, new_password: e.target.value })} /></Field>
        <Field label="确认新密码" required className="span-2"><Input required minLength={10} maxLength={200} type="password" autoComplete="new-password" value={resetForm.confirm} onChange={e => setResetForm({ ...resetForm, confirm: e.target.value })} /></Field>
      </form>
    </Modal>
  </div>
}
