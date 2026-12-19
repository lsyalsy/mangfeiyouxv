import React, { useEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import {
  LayoutDashboard, Plane, Map, Route, ClipboardList, AlertCircle, Boxes,
  Cable, GitBranch, BarChart3, Settings, Search, Bell, CircleHelp,
  ChevronDown, Leaf, Menu, X, Database, Wifi, WifiOff, UserRound,
  ChevronRight, UsersRound, KeyRound, LogOut, ShieldCheck, FlaskConical,
} from 'lucide-react'
import { api, roleLabels, useApp, formatNumber } from '../store.jsx'
import { tableNeedsScrollHint } from '../responsive.js'
import { Button, Field, Input, Modal, StatusBadge } from './UI.jsx'
import RuntimeModeBar from './RuntimeModeBar.jsx'
import '../experiments.css'

const navigation = [
  { section: '工作台', items: [
    { to: '/', label: '运行总览', icon: LayoutDashboard, end: true },
    { to: '/cockpit', label: '飞行驾驶舱', icon: Plane },
    { to: '/missions', label: '任务中心', icon: ClipboardList },
  ]},
  { section: '果园与决策', items: [
    { to: '/orchard', label: '数字果园', icon: Map },
    { to: '/routes', label: '航路网与航线', icon: Route },
    { to: '/events', label: '事件与处方', icon: AlertCircle, badgeKey: 'events' },
    { to: '/evaluation', label: '推演与评价', icon: BarChart3 },
    { to: '/experiments', label: '实验与回放', icon: FlaskConical },
  ]},
  { section: '设备与集成', items: [
    { to: '/devices', label: '设备管理', icon: Boxes },
    { to: '/integrations', label: '接入中心', icon: Cable },
    { to: '/rules', label: '规则链', icon: GitBranch },
  ]},
  { section: '系统', items: [
    { to: '/evidence', label: '证据与复现', icon: Database },
    { to: '/users', label: '用户与审计', icon: UsersRound, adminOnly: true },
    { to: '/settings', label: '平台设置', icon: Settings },
  ]},
]

const flatNav = navigation.flatMap(group => group.items)
const passwordInitial = { current_password: '', new_password: '', confirm: '' }

export default function Layout() {
  const { data, health, user, logout, canWrite, isAdmin, toast } = useApp()
  const [mobileOpen, setMobileOpen] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [helpOpen, setHelpOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [passwordOpen, setPasswordOpen] = useState(false)
  const [passwordForm, setPasswordForm] = useState(passwordInitial)
  const [changingPassword, setChangingPassword] = useState(false)
  const [passwordError, setPasswordError] = useState('')
  const [loggingOut, setLoggingOut] = useState(false)
  const accountRef = useRef(null)
  const location = useLocation()
  const navigate = useNavigate()
  const eventTotal = data?.manifest?.totals?.events
  const visibleNav = useMemo(() => navigation.map(group => ({
    ...group,
    items: group.items.filter(item => !item.adminOnly || isAdmin).map(item => (
      item.badgeKey === 'events'
        ? { ...item, badge: eventTotal != null ? formatNumber(eventTotal) : '' }
        : item
    )),
  })).filter(group => group.items.length), [isAdmin, eventTotal])
  const current = flatNav.find(item => item.end ? location.pathname === '/' : location.pathname.startsWith(item.to))
  const reviewCount = data?.review_count || 0
  const displayName = user?.display_name || user?.username || '已登录用户'

  useEffect(() => {
    setAccountOpen(false)
    setMobileOpen(false)
    setSearchOpen(false)
  }, [location.pathname])

  useEffect(() => {
    const root = document.querySelector('.page-content')
    if (!root) return undefined
    const markScrollableTables = () => {
      root.querySelectorAll('.table-wrap').forEach(wrap => {
        wrap.classList.toggle('is-scrollable', tableNeedsScrollHint(wrap.scrollWidth, wrap.clientWidth))
      })
    }
    markScrollableTables()
    const observer = new MutationObserver(markScrollableTables)
    observer.observe(root, { childList: true, subtree: true })
    window.addEventListener('resize', markScrollableTables)
    const timer = setTimeout(markScrollableTables, 300)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', markScrollableTables)
      clearTimeout(timer)
    }
  }, [location.pathname])

  useEffect(() => {
    if (!accountOpen) return undefined
    const close = event => {
      if (accountRef.current && !accountRef.current.contains(event.target)) setAccountOpen(false)
    }
    const onKey = event => { if (event.key === 'Escape') setAccountOpen(false) }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', onKey)
    }
  }, [accountOpen])

  const openPassword = () => {
    setPasswordForm(passwordInitial)
    setPasswordError('')
    setAccountOpen(false)
    setPasswordOpen(true)
  }

  const changePassword = async event => {
    event.preventDefault()
    if (!passwordForm.current_password || !passwordForm.new_password) {
      setPasswordError('请输入当前密码和新密码')
      return
    }
    if (passwordForm.new_password.length < 10 || passwordForm.new_password.length > 200) {
      setPasswordError('新密码长度需为 10~200 位')
      return
    }
    if (passwordForm.new_password !== passwordForm.confirm) {
      setPasswordError('两次输入的新密码不一致')
      return
    }
    setChangingPassword(true)
    setPasswordError('')
    try {
      const result = await api('/api/auth/password', {
        method: 'POST',
        body: {
          current_password: passwordForm.current_password,
          new_password: passwordForm.new_password,
        },
      })
      toast(result.notice || '密码已修改，其他会话已退出')
      setPasswordOpen(false)
      setPasswordForm(passwordInitial)
    } catch (error) {
      setPasswordError(error.message)
    } finally {
      setChangingPassword(false)
    }
  }

  const doLogout = async () => {
    setLoggingOut(true)
    try {
      await logout()
      navigate('/', { replace: true })
    } catch (error) {
      if (error.status !== 401) toast(error.message, 'error')
    } finally {
      setLoggingOut(false)
    }
  }

  const results = useMemo(() => {
    const keyword = query.trim().toLowerCase()
    if (!keyword) return { pages: [], devices: [] }
    const pages = visibleNav.flatMap(group => group.items).filter(item => item.label.toLowerCase().includes(keyword))
    const devices = (data?.devices || []).filter(item => `${item.name} ${item.id} ${item.model}`.toLowerCase().includes(keyword)).slice(0, 4)
    return { pages, devices }
  }, [query, data, visibleNav])

  const go = path => {
    navigate(path)
    setSearchOpen(false)
    setQuery('')
    setMobileOpen(false)
  }

  return <div className="app-shell">
    {mobileOpen && <div className="mobile-scrim" onClick={() => setMobileOpen(false)} />}
    <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}>
      <div className="brand">
        <div className="brand-mark"><Leaf size={22} strokeWidth={1.8} /></div>
        <div className="brand-text"><strong>芒飞有序</strong><span>MANGO ORCHARD OS</span></div>
        <button className="mobile-close" onClick={() => setMobileOpen(false)} aria-label="关闭导航"><X size={19} /></button>
      </div>
      <div className="site-switcher">
        <div className="site-icon"><Map size={16} /></div>
        <div><strong>攀西芒果园 · 候选样地</strong><span>P01 / 约 100 亩设计场景</span></div>
        <ChevronDown size={14} />
      </div>
      <nav className="side-nav" aria-label="主导航">
        {visibleNav.map(group => <div className="nav-group" key={group.section}>
          <div className="nav-section">{group.section}</div>
          {group.items.map(item => <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
            onClick={() => setMobileOpen(false)}
          >
            <item.icon size={17} strokeWidth={1.8} />
            <span>{item.label}</span>
            {item.to === '/events' && reviewCount > 0 && <em className="nav-count">{reviewCount}</em>}
            {item.to === '/integrations' && <span className="nav-mini-dot" />}
          </NavLink>)}
        </div>)}
      </nav>
      <div className="sidebar-bottom">
        <div className="local-mode-card">
          <Database size={16} />
          <div><strong>MySQL 中心库</strong><span>业务记录共享 · 历史证据只读</span></div>
        </div>
        <div className="account-wrap" ref={accountRef}>
          {accountOpen && <div className="account-menu">
            <div className="account-menu-head"><strong>{displayName}</strong><span>@{user?.username} · {roleLabels[user?.role] || user?.role}</span></div>
            <button type="button" onClick={openPassword}><KeyRound size={15} />修改密码</button>
            {isAdmin && <button type="button" onClick={() => go('/users')}><UsersRound size={15} />用户与审计</button>}
            <button type="button" className="account-logout" disabled={loggingOut} onClick={doLogout}><LogOut size={15} />{loggingOut ? '正在退出…' : '退出登录'}</button>
          </div>}
          <button type="button" className="user-row account-trigger" aria-expanded={accountOpen} onClick={() => setAccountOpen(value => !value)}>
            <div className="avatar"><UserRound size={16} /></div>
            <div><strong>{displayName}</strong><span>{roleLabels[user?.role] || user?.role}{!canWrite ? ' · 只读' : ''}</span></div>
            <ChevronDown size={14} />
          </button>
        </div>
      </div>
    </aside>

    <div className="main-shell">
      <header className="topbar">
        <div className="topbar-left">
          <button className="mobile-menu" onClick={() => setMobileOpen(true)} aria-label="打开导航"><Menu size={20} /></button>
          <div className="breadcrumb"><span>芒飞有序</span><ChevronRight size={13} /><strong>{current?.label || '平台'}</strong></div>
        </div>
        <div className="topbar-right">
          <button className="top-icon mobile-account" title={`${displayName} · 账号菜单`} onClick={() => { setMobileOpen(true); setTimeout(() => setAccountOpen(true), 0) }}><UserRound size={18} /></button>
          <button className="global-search" onClick={() => setSearchOpen(true)}>
            <Search size={15} /><span>搜索设备、功能…</span><kbd>Ctrl K</kbd>
          </button>
          <span className={`connection-pill ${health ? 'is-online' : 'is-offline'}`} title={health ? '本机 API 已连接' : '本机 API 未连接'}>
            {health ? <Wifi size={14} /> : <WifiOff size={14} />}
            <span>{health ? '本机服务正常' : '服务未连接'}</span>
          </span>
          <button className="top-icon" title="使用说明" onClick={() => setHelpOpen(true)}><CircleHelp size={18} /></button>
          <button className="top-icon notification-button" title="事件提示" onClick={() => go('/events')}><Bell size={18} /><i /></button>
        </div>
      </header>
      <RuntimeModeBar />
      <main className="page-content"><Outlet /></main>
      <footer className="app-footer">
        <span>“芒”飞有序 · 大学生创新创业训练项目原型</span>
        <span>SITL 已验证 ≠ 实机已接入 · 合成数据 ≠ 真实精度</span>
      </footer>
    </div>

    <Modal open={searchOpen} onClose={() => setSearchOpen(false)} title="搜索平台" description="按功能名称、设备名称或设备编号查找" width={580}>
      <div className="command-search"><Search size={18} /><input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="例如：事件、PX4、接入…" /></div>
      <div className="command-results">
        {!query && <p className="command-hint">输入关键词开始搜索。业务记录来自 MySQL 中心库，历史证据文件保持只读。</p>}
        {results.pages.length > 0 && <div className="command-group"><span>功能</span>{results.pages.map(item => <button key={item.to} onClick={() => go(item.to)}><item.icon size={16} />{item.label}<ChevronRight size={14} /></button>)}</div>}
        {results.devices.length > 0 && <div className="command-group"><span>设备</span>{results.devices.map(item => <button key={item.id} onClick={() => go(`/devices?device=${encodeURIComponent(item.id)}`)}><Plane size={16} /><div>{item.name}<small>{item.id}</small></div><StatusBadge tone={item.status === 'OFFLINE' ? 'neutral' : 'blue'}>{item.status_label}</StatusBadge></button>)}</div>}
        {query && !results.pages.length && !results.devices.length && <p className="command-hint">没有找到匹配项。</p>}
      </div>
    </Modal>

    <Modal open={helpOpen} onClose={() => setHelpOpen(false)} title="这个平台现在能做什么？" description="先明确数据边界，再用于答辩或设备联调" width={680} footer={<button className="button button-primary" onClick={() => setHelpOpen(false)}>知道了</button>}>
      <div className="help-grid">
        <section><h3>按角色协作</h3><p>管理员管理用户、角色、启用状态和审计；编辑成员可保存 MySQL 中的任务/航线草稿、复核事件、登记设备并接收 JSON 遥测；查看者只读，处方试算仍可使用。</p></section>
        <section><h3>尚未接通</h3><p>真实无人机控制、果园 RTK/地图、实时视频、MQTT/ROS 2/MAVLink 在线适配、多机协同与自动调度。界面中的按钮不会向后端发送起飞或喷施指令。</p></section>
        <section><h3>数据口径</h3><p>用户、设备、草稿、复核、遥测和审计写入 MySQL；原始事件与历史证据文件只读。{data?.showcase?.display_tree_count ?? '—'} 株展示模型不是 {formatNumber(data?.project?.design_tree_count)} 株正式果园，{formatNumber(data?.manifest?.totals?.events)} 条事件是注入测试事件，点云 F1=1.0 仅为合成回归。</p></section>
        <section><h3>部署边界</h3><p>默认仅监听 <code>127.0.0.1:8787</code>。登录与 CSRF 校验不等同于 HTTPS、公网安全或完整生产运维；开放局域网前需另行确认部署、备份与访问控制。</p></section>
      </div>
    </Modal>

    <Modal open={passwordOpen} onClose={() => setPasswordOpen(false)} title="修改登录密码" description="密码长度 10~200 位；修改成功后其他会话将退出" width={480} footer={<>
      <Button onClick={() => setPasswordOpen(false)}>取消</Button>
      <Button variant="primary" form="password-form" type="submit" loading={changingPassword}>确认修改</Button>
    </>}>
      <form id="password-form" className="form-grid" onSubmit={changePassword}>
        {passwordError && <div className="span-2 login-error" role="alert">{passwordError}</div>}
        <Field label="当前密码" required className="span-2"><Input required type="password" autoComplete="current-password" value={passwordForm.current_password} onChange={e => setPasswordForm({ ...passwordForm, current_password: e.target.value })} /></Field>
        <Field label="新密码" required className="span-2" hint="不要使用与其他系统相同的密码。"><Input required minLength={10} maxLength={200} type="password" autoComplete="new-password" value={passwordForm.new_password} onChange={e => setPasswordForm({ ...passwordForm, new_password: e.target.value })} /></Field>
        <Field label="确认新密码" required className="span-2"><Input required minLength={10} maxLength={200} type="password" autoComplete="new-password" value={passwordForm.confirm} onChange={e => setPasswordForm({ ...passwordForm, confirm: e.target.value })} /></Field>
      </form>
    </Modal>
  </div>
}
