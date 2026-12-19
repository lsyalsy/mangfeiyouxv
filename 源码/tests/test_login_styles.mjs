import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const SOURCE_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const PLATFORM = path.join(SOURCE_DIR, 'platform')
const LOGIN_JSX = path.join(PLATFORM, 'src/pages/Login.jsx')
const LOGIN_CSS = path.join(PLATFORM, 'src/login.css')
const STYLES_CSS = path.join(PLATFORM, 'src/styles.css')
const MAIN_JSX = path.join(PLATFORM, 'src/main.jsx')

function read(file) {
  return readFileSync(file, 'utf-8')
}

function cssClassNames(css) {
  return new Set([...css.matchAll(/\.(login-[a-z0-9-]+)/g)].map(match => match[1]))
}

test('登录页样式随 Login 组件显式导入，且全站 tokens 由入口加载', () => {
  const loginSource = read(LOGIN_JSX)
  assert.match(loginSource, /import\s+['"]\.\.\/login\.css['"]/, 'Login.jsx 必须导入 login.css')
  assert.match(read(MAIN_JSX), /import\s+['"]\.\/styles\.css['"]/, 'main.jsx 必须加载 styles.css tokens')
  assert.ok(existsSync(LOGIN_CSS), 'login.css 必须存在')
})

test('Login.jsx 使用的所有 login-* 类名都有对应 CSS 规则', () => {
  const loginSource = read(LOGIN_JSX)
  const used = new Set()
  for (const match of loginSource.matchAll(/className=(?:"([^"]+)"|\{`([^`]+)`\})/g)) {
    const raw = match[1] || match[2] || ''
    for (const token of raw.split(/\s+/)) {
      if (token.startsWith('login-')) used.add(token)
    }
  }
  assert.ok(used.size >= 15, `应识别到登录页类名，实际 ${used.size} 个`)
  const defined = new Set([
    ...cssClassNames(read(LOGIN_CSS)),
    ...cssClassNames(read(STYLES_CSS)),
  ])
  const missing = [...used].filter(name => !defined.has(name))
  assert.deepEqual(missing, [], `缺少登录页样式规则：${missing.join(', ')}`)
})

test('login.css 引用的主题 tokens 均在 styles.css 中定义，且包含移动端适配', () => {
  const loginCss = read(LOGIN_CSS)
  const stylesCss = read(STYLES_CSS)
  const definedTokens = new Set([...stylesCss.matchAll(/(--[a-z0-9-]+)\s*:/g)].map(match => match[1]))
  const usedTokens = new Set([...loginCss.matchAll(/var\((--[a-z0-9-]+)\)/g)].map(match => match[1]))
  assert.ok(usedTokens.size > 0, 'login.css 应使用站内主题 tokens')
  const missing = [...usedTokens].filter(token => !definedTokens.has(token))
  assert.deepEqual(missing, [], `login.css 使用了未定义 tokens：${missing.join(', ')}`)
  assert.match(loginCss, /@media\s*\(max-width:\s*820px\)/, 'login.css 应包含移动端布局')
  assert.match(loginCss, /\.login-page\s*\{[^}]*min-height:\s*100vh/s, '登录页应占满视口')
})

test('若存在构建产物，登录页关键样式必须进入构建后的 CSS', () => {
  const assetsDir = path.join(PLATFORM, 'dist/assets')
  if (!existsSync(assetsDir)) return
  const cssFiles = readdirSync(assetsDir).filter(name => name.endsWith('.css'))
  assert.ok(cssFiles.length > 0, '构建产物应包含 CSS')
  const bundled = cssFiles.map(name => read(path.join(assetsDir, name))).join('\n')
  for (const selector of ['.login-page', '.login-story', '.login-card', '.login-input-wrap', '.login-submit']) {
    assert.ok(bundled.includes(selector), `构建后 CSS 缺少 ${selector}`)
  }
  assert.ok(bundled.includes('--green:'), '构建后 CSS 应保留主题 tokens')
})
