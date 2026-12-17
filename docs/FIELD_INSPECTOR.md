# 字段检查器 · 0.4.1

输入准确的字段路径，查找函数、回调和模块顶层对这个字段的直接写入。默认按文件、行、列排序。报告包含局部源码，分享前请检查内容。

## 从项目目录运行

使用 Python 3.9+，先运行 `python -m pip install -U "makotrace[js]"` 安装或升级。

```powershell
makotrace inspect ./src --field actor.needs.stress --out writes.html
makotrace query ./src --action field --field actor.needs.stress --limit 10 --no-json
makotrace query ./src --action field --field actor.needs.stress --file game.vue --offset 10
```

用浏览器打开新生成的 HTML。点击“减去负数”筛选值得核对的操作，搜索函数名或表达式，再展开源码。输出必须为尚不存在的 HTML 文件。需要对照转换函数与配置时，请扫描包含这些文件的公共目录。只传单个文件会限制跨文件推导。

## MCP 与快照

启动 `makotrace mcp ./src`，调用 `inspect_field`。以下参数只查询已载入的分析结果。

```json
{"field":"actor.needs.stress","file":"game.vue","version":"new","limit":20,"offset":0}
```

省略 file 可跨文件查找。limit 范围为 1 到 100。用 next_offset 取下一页，null 表示结束。warning_count 为全部匹配中的提示数。复制 symbol 或 callee 即可用 read_source 查看对应定义。修改代码或配置后调用 refresh_project。

inspect 和 query 均支持 `--snapshot` 读取 graph 生成的 JSON 或完整离线图，差异快照可选 `--version old`。历史快照无法自动补全旧分析器未采集的写入。字段报告仅供阅读，不能反向载入。

## 如何理解结果

- 直接赋值 `a.x = 2` 记录目标值，增量未知。`a.x += 2` 和 `a.x = a.x + 2` 按数值假设推导 +2。遇到 Math.min/max 限幅，`delta` 仍表示限幅前的变化；另用 `bounded` / `bounds` 标明限幅器。`operand` 是限幅前操作数，`result` 只在能证明最终赋值结果时出现（例如 `Math.max(0, -4)`：`operand=-4`、`result=0`，不会把 -4 当作最终赋值）。
- 条件表达式、`??`、嵌套分支和连续加减会列出候选：唯一时填 `delta`；多个分支或未知分支时 `delta` 为空，改用 `delta_candidates`（候选增量）、`operands`（候选操作数）、`candidates`（带操作数/增量/结果的候选明细）和 `candidates_complete`。同一 const 的多次引用保留同一个分支选择；`const k=a?1:3; x.v+=k-k` 只得到 0。候选预算为 8；超过预算会标记 `candidate_budget_exceeded` 并按未知处理，不强行断言方向。
- 局部 const 保存的是声明时的值：若初始化式引用了目标字段（`const old=x.v`），后续不会把它重新当作当前 `x.v` 求值；跨写入或未知调用后按未知处理。幂运算先做范围/工作量预检查，表达式求值有步数上限（超限标记 `evaluation_limit_exceeded`）。
- 转换函数调用证据里 `returned` 是调用本身的返回值，与整个赋值/表达式算出的 `operand`/`delta` 分开；例如 `lookup('gain') * 2` 会显示调用返回 3、增量 6，不会把 6 写成函数返回。
- `subtract_negative` 只在所有可推导分支都是“减去负数”时出现；混合方向、未知分支不会断言唯一数值。它可能符合设计，需对照文案和测试确认。
- 支持数值字面量、同一代码块的简单 const、解析成功的单参数 JSON 查表函数和特定的正负档位转换结构。转换函数必须匹配完整受支持的 AST 结构，不按函数名猜结果。只读取扫描目录内由相对路径显式导入、大小不超过 64 KiB 的 JSON 对象；非数值项保留 `callee` / `config` / `key` / `configured` 和 `value_unknown`，但不会推导数值。快照保存命中项，无需重新访问原文件。
- 匿名回调（Vue watch、事件回调、数组回调和赋值右侧的匿名函数等）有独立符号与作用域，写入归属和原始行列不会被外层函数吞掉或重复收集。内联 `<script setup>` 首行脚本保留起始列偏移（按 UTF-8 字节列），后续行不重复偏移。类方法/构造器中的 `this.x`（含嵌套属性）沿用方法 owner；普通函数中的 `this` 会标记 `this_scope=function` / `this_uncertain=true`。模块顶层散语句归到 `file::<module>`。
- 目标为动态/计算属性（如 `obj[key]`、`this.data[this.next]`）时不推断动态字段本身，但下标/对象表达式里的独立静态写入会单独收录（如 `y[x.v++]=2` 收录 `x.v++` 一次）。
- 分析不执行项目，不推断运行时类型、对象别名、动态键、配置被修改后的效果或多次结算的净值。同名 `this.x` 仍按静态 owner 分组，不区分多个运行时实例。动态/计算属性目标本身、模板事件、`export default { ... }` 对象初始化里的顶层求值以及未登记的执行方式可能遗漏。旧快照缺少新字段时按未知/部分证据展示，不会重新访问原文件补齐。没有命中时先检查扫描错误与输入范围。

