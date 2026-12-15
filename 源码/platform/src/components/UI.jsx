import React, { Component, useEffect } from 'react'
import { X, Inbox, AlertTriangle, LoaderCircle, ChevronLeft, ChevronRight, ExternalLink } from 'lucide-react'

export function StatusBadge({ children, tone = 'neutral', dot = false }) {
  return <span className={`badge badge-${tone}`}>{dot && <span className="status-dot" />}{children}</span>
}

export function PageHeader({ eyebrow, title, description, actions }) {
  return <div className="page-header">
    <div>
      {eyebrow && <div className="eyebrow">{eyebrow}</div>}
      <h1>{title}</h1>
      {description && <p>{description}</p>}
    </div>
    {actions && <div className="page-actions">{actions}</div>}
  </div>
}

export function Panel({ title, subtitle, action, children, className = '', flush = false, id }) {
  return <section className={`panel ${flush ? 'panel-flush' : ''} ${className}`} id={id}>
    {(title || action) && <header className="panel-header">
      <div>{title && <h2>{title}</h2>}{subtitle && <p>{subtitle}</p>}</div>
      {action && <div className="panel-action">{action}</div>}
    </header>}
    {children}
  </section>
}

export function Button({ children, variant = 'secondary', size = 'md', icon: Icon, loading, className = '', ...props }) {
  return <button className={`button button-${variant} button-${size} ${className}`} {...props}>
    {loading ? <LoaderCircle size={15} className="spin" /> : Icon && <Icon size={15} />}
    {children}
  </button>
}

export function IconButton({ label, icon: Icon, className = '', ...props }) {
  return <button className={`icon-button ${className}`} aria-label={label} title={label} {...props}>
    <Icon size={17} />
  </button>
}

export function EmptyState({ icon: Icon = Inbox, title, description, action, compact = false }) {
  return <div className={`empty-state ${compact ? 'empty-compact' : ''}`}>
    <div className="empty-icon"><Icon size={22} /></div>
    <h3>{title}</h3>
    {description && <p>{description}</p>}
    {action}
  </div>
}

export function Notice({ tone = 'info', children, title, action }) {
  return <div className={`notice notice-${tone}`} role="note">
    {tone === 'warning' && <AlertTriangle size={16} className="notice-icon" />}
    <div className="notice-content">{title && <strong>{title}</strong>}<div>{children}</div></div>
    {action}
  </div>
}

export function Modal({ open, onClose, title, description, children, footer, width = 620 }) {
  useEffect(() => {
    if (!open) return
    const onKey = event => { if (event.key === 'Escape') onClose?.() }
    document.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [open, onClose])
  if (!open) return null
  return <div className="modal-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose?.() }}>
    <section className="modal" style={{ '--modal-width': `${width}px` }} role="dialog" aria-modal="true" aria-label={title}>
      <header className="modal-header">
        <div><h2>{title}</h2>{description && <p>{description}</p>}</div>
        <IconButton label="关闭" icon={X} onClick={onClose} />
      </header>
      <div className="modal-body">{children}</div>
      {footer && <footer className="modal-footer">{footer}</footer>}
    </section>
  </div>
}

export function Drawer({ open, onClose, title, subtitle, children, footer, width = 520 }) {
  useEffect(() => {
    if (!open) return
    const onKey = event => { if (event.key === 'Escape') onClose?.() }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])
  return <>
    <div className={`drawer-scrim ${open ? 'is-open' : ''}`} onClick={onClose} />
    <aside className={`drawer ${open ? 'is-open' : ''}`} style={{ '--drawer-width': `${width}px` }} aria-hidden={!open}>
      <header className="drawer-header">
        <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
        <IconButton label="关闭详情" icon={X} onClick={onClose} />
      </header>
      <div className="drawer-body">{open && children}</div>
      {footer && <footer className="drawer-footer">{footer}</footer>}
    </aside>
  </>
}

export function Field({ label, hint, required, children, className = '' }) {
  return <label className={`field ${className}`}>
    <span className="field-label">{label}{required && <em>*</em>}</span>
    {children}
    {hint && <span className="field-hint">{hint}</span>}
  </label>
}

export function Input(props) { return <input className="input" {...props} /> }
export function Select({ children, ...props }) { return <select className="input select" {...props}>{children}</select> }
export function Textarea(props) { return <textarea className="input textarea" {...props} /> }

export function Pagination({ page, pageSize, total, onPage }) {
  const pages = Math.max(1, Math.ceil(total / pageSize))
  return <div className="pagination">
    <span>共 {total} 条 · 第 {page} / {pages} 页</span>
    <div>
      <IconButton label="上一页" icon={ChevronLeft} disabled={page <= 1} onClick={() => onPage(page - 1)} />
      <IconButton label="下一页" icon={ChevronRight} disabled={page >= pages} onClick={() => onPage(page + 1)} />
    </div>
  </div>
}

export function KeyValue({ items, columns = 1 }) {
  return <dl className={`key-value key-value-${columns}`}>
    {items.filter(item => item && !item.hidden).map((item, index) => <div key={`${item.label}-${index}`}>
      <dt>{item.label}</dt><dd>{item.value ?? '—'}</dd>
    </div>)}
  </dl>
}

export function SourceLink({ path, children = '查看来源' }) {
  return <a className="source-link" href={`file:///${String(path).replaceAll('\\', '/')}`} target="_blank" rel="noreferrer">
    {children}<ExternalLink size={12} />
  </a>
}

export class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('平台页面渲染异常：', error, info?.componentStack)
  }

  render() {
    if (this.state.error) {
      return <div className="fatal-error">
        <Notice tone="warning" title="当前页面渲染失败">其他页面和本机数据服务不受影响。可刷新页面，或返回运行总览。</Notice>
        <p><code>{this.state.error.message}</code></p>
        <div className="page-actions">
          <Button variant="primary" onClick={() => window.location.reload()}>刷新页面</Button>
          <Button onClick={() => { window.location.href = '/' }}>返回总览</Button>
        </div>
      </div>
    }
    return this.props.children
  }
}

export function LoadingPage({ message = '正在读取项目证据…' }) {
  return <div className="page-loading"><LoaderCircle className="spin" size={28} /><span>{message}</span></div>
}

export function ErrorPage({ message, onRetry }) {
  return <div className="fatal-error">
    <Notice tone="warning" title="暂时无法连接本机数据服务">{message}</Notice>
    <p>请确认已运行 <code>python server.py</code>，并通过 <code>http://127.0.0.1:8787</code> 或 Vite 开发地址访问。</p>
    <Button variant="primary" onClick={onRetry}>重新连接</Button>
  </div>
}
