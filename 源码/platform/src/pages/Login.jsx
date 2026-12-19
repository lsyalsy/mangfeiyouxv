import React, { useState } from 'react'
import {
  ArrowRight, Database, Eye, EyeOff, Leaf, LockKeyhole,
  ShieldCheck, UserRound, WifiOff,
} from 'lucide-react'
import { useApp } from '../store.jsx'
import { Button, Input, Notice } from '../components/UI.jsx'
import '../login.css'

export default function Login() {
  const { login, authError, checkSession } = useApp()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')

  const submit = async event => {
    event.preventDefault()
    if (!username.trim() || !password) {
      setError('请输入用户名和密码')
      return
    }
    setSubmitting(true)
    setError('')
    try {
      await login(username.trim(), password)
      setPassword('')
    } catch (err) {
      setError(err.message || '登录失败，请稍后重试')
    } finally {
      setSubmitting(false)
    }
  }

  return <div className="login-page">
    <div className="login-grid" aria-hidden="true" />
    <div className="login-glow login-glow-green" aria-hidden="true" />
    <div className="login-glow login-glow-blue" aria-hidden="true" />

    <section className="login-story">
      <div className="login-brand">
        <div className="login-brand-mark"><Leaf size={25} strokeWidth={1.7} /></div>
        <div><strong>芒飞有序</strong><span>MANGO ORCHARD OS</span></div>
      </div>
      <div className="login-story-content">
        <div className="eyebrow">ORCHARD OPERATIONS · 多用户工作台</div>
        <h1>让每一次巡检、复核<br />与飞行证据都有迹可循</h1>
        <p>围绕果园地块、设备、任务、航线与事件证据，为项目组提供统一的数据视图和清晰的角色分工。</p>
        <div className="login-features">
          <div><span><Database size={18} /></span><div><strong>MySQL 中心库</strong><small>业务记录集中保存，团队共享同一份工作进展</small></div></div>
          <div><span><ShieldCheck size={18} /></span><div><strong>角色与操作审计</strong><small>管理员、编辑成员、只读查看者按权限协作</small></div></div>
        </div>
      </div>
      <div className="login-story-foot">
        <span>SITL 已验证 ≠ 实机已接入</span>
        <span>合成数据 ≠ 真实精度</span>
      </div>
    </section>

    <section className="login-form-side">
      <div className="login-card">
        <div className="login-mobile-brand">
          <div className="login-brand-mark"><Leaf size={21} /></div>
          <strong>芒飞有序</strong>
        </div>
        <div className="login-heading">
          <span className="login-welcome">欢迎回来</span>
          <h2>登录果园工作台</h2>
          <p>使用管理员分配的账号继续。账号不开放公开注册。</p>
        </div>

        {authError && <Notice tone="error" title="暂时无法连接平台服务">
          <span>{authError}</span>
          <button className="text-button" type="button" onClick={() => checkSession()}><WifiOff size={13} />重新检测</button>
        </Notice>}
        {error && <div className="login-error" role="alert">{error}</div>}

        <form className="login-form" onSubmit={submit}>
          <label className="field">
            <span className="field-label">用户名</span>
            <span className="login-input-wrap"><UserRound size={16} /><Input
              autoFocus
              required
              autoComplete="username"
              maxLength={64}
              value={username}
              onChange={event => setUsername(event.target.value)}
              placeholder="请输入用户名"
            /></span>
          </label>
          <label className="field">
            <span className="field-label">密码</span>
            <span className="login-input-wrap"><LockKeyhole size={16} /><Input
              required
              type={showPassword ? 'text' : 'password'}
              autoComplete="current-password"
              value={password}
              onChange={event => setPassword(event.target.value)}
              placeholder="请输入密码"
            /><button
              type="button"
              className="login-password-toggle"
              aria-label={showPassword ? '隐藏密码' : '显示密码'}
              onClick={() => setShowPassword(value => !value)}
            >{showPassword ? <EyeOff size={16} /> : <Eye size={16} />}</button></span>
          </label>
          <Button className="login-submit" variant="primary" size="lg" type="submit" loading={submitting}>
            {submitting ? '正在验证…' : '登录工作台'}{!submitting && <ArrowRight size={16} />}
          </Button>
        </form>

        <div className="login-security-note">
          <ShieldCheck size={15} />
          <p>登录状态由 HttpOnly 会话 Cookie 保存，前端不读取或保存会话令牌。</p>
        </div>
      </div>
      <footer className="login-footer">
        <span>MySQL 中心库 · 历史证据只读</span>
        <span>项目原型 · 非公网生产服务</span>
      </footer>
    </section>
  </div>
}
