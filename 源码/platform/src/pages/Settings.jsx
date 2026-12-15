import React, { useEffect, useState } from 'react'
import { roleLabels, useApp } from '../store.jsx'
import { PageHeader, Panel, Button, Field, Select, Notice, StatusBadge, KeyValue } from '../components/UI.jsx'
import { Check, RotateCcw, ShieldCheck, Database, Palette } from 'lucide-react'

const defaults = { fontSize: '14', density: 'comfortable', motion: 'full', sourceLabels: true, color: 'green' }

export default function Settings() {
  const { data, toast, health, user, isAdmin } = useApp()
  const [settings, setSettings] = useState(() => {
    try { return { ...defaults, ...JSON.parse(localStorage.getItem('mango-ui-settings') || '{}') } }
    catch { return defaults }
  })

  useEffect(() => {
    document.documentElement.dataset.fontSize = settings.fontSize
    document.documentElement.dataset.density = settings.density
    document.documentElement.dataset.motion = settings.motion
    document.documentElement.dataset.sourceLabels = settings.sourceLabels ? 'show' : 'hide'
    localStorage.setItem('mango-ui-settings', JSON.stringify(settings))
  }, [settings])

  const update = (key, value) => setSettings(current => ({ ...current, [key]: value }))

  return (<div className="page">
    <PageHeader eyebrow="WORKSPACE PREFERENCES" title="平台设置" description="界面偏好仅保存在当前浏览器；不改变项目申报书格式、事件库或任何运行证据。" actions={<Button icon={RotateCcw} onClick={() => { setSettings(defaults); toast('已恢复默认界面设置') }}>恢复默认</Button>} />
    <div className="settings-grid">
      <Panel title="字体与布局" subtitle="默认正文 14 px、辅助文字 12 px；适配后台信息密度">
        <div className="form-grid">
          <Field label="正文字号"><Select value={settings.fontSize} onChange={e => update('fontSize', e.target.value)}><option value="13">13 px（紧凑）</option><option value="14">14 px（默认）</option><option value="15">15 px（较大）</option><option value="16">16 px（演示投影）</option></Select></Field>
          <Field label="表格密度"><Select value={settings.density} onChange={e => update('density', e.target.value)}><option value="comfortable">舒适</option><option value="compact">紧凑</option></Select></Field>
          <Field label="动效"><Select value={settings.motion} onChange={e => update('motion', e.target.value)}><option value="full">保留必要过渡</option><option value="reduced">减少动效</option></Select></Field>
          <Field label="主题色"><Select value={settings.color} onChange={e => update('color', e.target.value)}><option value="green">芒果园绿（默认）</option><option value="blue">低空蓝</option></Select></Field>
          <label className="switch-field span-2"><span><strong>显示数据来源标记</strong><small>在页面底部保留 SITL / 合成 / 未配准等提示</small></span><input type="checkbox" checked={settings.sourceLabels} onChange={e => update('sourceLabels', e.target.checked)} /></label>
        </div>
        <div className="typography-preview"><span className="eyebrow">TYPOGRAPHY PREVIEW</span><h3>果园巡检与多机调度</h3><p>每株果树拥有唯一 ID 与独立属性；几何可以分块合并，事件与处方仍可定位到单株。</p><small>辅助文字：SITL 已验证 ≠ 实机已接入，合成数据 ≠ 真实精度。</small></div>
      </Panel>

      <div className="settings-side">
        <Panel title="服务与当前账号">
          <StatusBadge tone={health ? 'green' : 'red'} dot>{health ? 'API 已连接 · 默认 127.0.0.1:8787' : 'API 未连接'}</StatusBadge>
          <KeyValue items={[
            { label: '当前用户', value: `${user?.display_name || user?.username}（@${user?.username}）` },
            { label: '全局角色', value: roleLabels[user?.role] || user?.role },
            { label: '运行模式', value: 'MYSQL_MULTIUSER_CONSOLE' },
            { label: '中心数据', value: 'MySQL：用户、设备、草稿、复核、遥测、审计' },
            { label: '历史证据', value: '原始事件 JSON 与飞行结果只读，不回写覆盖' },
            { label: '前端', value: 'React 18 + Vite + Three.js' },
          ]} />
        </Panel>
        <Panel title="安全与数据边界" subtitle="已具备基础认证与权限，但不是完整生产安全体系">
          <ul className="check-list"><li>会话 Cookie 为 HttpOnly，业务写请求校验 CSRF；密码以哈希保存。</li><li>角色分为 VIEWER / EDITOR / ADMIN，停用账号与重置密码会撤销现有会话。</li><li>设备 token 仅创建时显示，服务只保存 SHA-256 哈希。</li></ul>
          <ul className="check-list pending"><li>未实现按地块或项目的多租户隔离，所有用户共享当前业务数据。</li><li>HTTPS、公网防护、数据库备份恢复与完整密钥轮换需在部署时落实。</li><li>默认仅监听回环地址；开放局域网前需确认访问控制与部署边界。</li></ul>
          {isAdmin && <Notice tone="info" title="用户与审计">账号创建、角色调整、停用、密码重置及最近操作记录，请在侧栏“用户与审计”中操作。</Notice>}
        </Panel>
      </div>
    </div>
  </div>
)
}
