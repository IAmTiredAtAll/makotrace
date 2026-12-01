// 跨文件传参示例：app.js 中 show(total) → pad(total) 生成 param 边
export function pad(n) {
  const text = String(n)
  return text
}

export function load() {
  return 42
}
