// 响应式布局纯函数：供页面/测试复用，避免把小屏表格判断散落在 JSX 中。
export function tableNeedsScrollHint(scrollWidth, clientWidth) {
  return Number(scrollWidth) > Number(clientWidth) + 1
}
