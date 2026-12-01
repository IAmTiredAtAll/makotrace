# 自然语言概览树

`overview` 是“概览”的英文参数名。面向人和 AI 的输出均默认中文。

```sh
# 单文件离线树；省略数字也默认 10
makotrace graph examples/overview_demo.py --overview 10 --out overview.html

# 同一棵树的简短文本或精简结构
makotrace graph examples/overview_demo.py --overview 10 --ai
makotrace graph examples/overview_demo.py --overview 10 --only-json

# 聚焦原始函数所在组，或用返回的 expand 标识继续展开
makotrace graph examples/overview_demo.py --overview 10 --symbol 'overview_demo.py::create_report' --ai
makotrace graph examples/overview_demo.py --overview 10 --expand GROUP_TOKEN --ai

# 读取已有统一 JSON / HTML 快照
makotrace graph graph.json --snapshot --overview 10 --ai
```

上限可设 1–100，包含根节点、折叠项、共享引用和未定调用汇总。每次展开替换当前页，保持同一上限；返回可恢复上一层。界面可调节点数、查看原始函数/源码依据、复制本页 AI JSON。英文是 `--language en` 的可选描述语言。

上限为 1 时只显示当前根。只剩一个节点名额时会显示一项，并在父节点提供“其余 N 项”继续入口；AI JSON 的 `more` 和文本的 `more=...` 都可传给 `--expand`。

## 分组与描述

把循环归为一组，合并没有共享入边、关键条件或未定调用边界的连续调用。每个原始符号仍只有一个所属分组。项目首层按来源文件组织多个独立调用根；这是阅读分组，不宣称是运行时入口。共享目标显示引用，关键条件保留，放不下的部分变为可展开条目。

概览还会从内嵌 Python 源码补充多行 `if/else`、`for/while` 调用条件，不修改原始调用图。单行存在多个调用时只保留共同的条件；lambda 延迟调用不套用创建位置的条件。

分组、折叠和描述均在本地完成，不调用模型。描述优先采用 `mako:`，其次使用对应语言的 docstring，再从函数名或控制结构生成简短说明。陌生名称使用中性说明；本版没有自动理解任意业务语义的模型。

## 给节点写说明

```python
# mako: 读取用户资料
# mako: en: Load user profiles
def read_users(path):
    ...
```

也支持函数体内的 `# mako:`，以及 JS/TS/Vue script 中真正的 `// mako:` 和 `/* mako: ... */`。紧邻定义前的注释绑定到该定义，函数体注释绑定到最内层函数。字符串里的假注释不提取，普通注释不全量带出。

统一 graph JSON 在对应节点新增 `annotations` 和 `labels`；概览直接使用标签，依据区保留原文和行号。注释仅作展示，`mako: ignore` 不会排除函数或改变分析；纯注释改动不影响结构指纹。

## AI 输出与数据量

文本按树的真实父子顺序排列。JSON 使用 `makotrace.overview.v1`，包含本页最多 N 个节点、父节点、中文描述、分组/展开标识及少量条件信息，不包含全仓源码或全部分组成员。原始 `symbol` 可用于继续 `query --action source`，`expand` 可用于继续概览。

节点数限制不等同于 token 预算。输入量减少来自本地先分组、再只发送当前页。HTML 为支持离线展开和查源码仍内嵌完整阅读模型，不要把整个 HTML 当成 AI 精简输入。AI JSON 也不是 `query --snapshot` 的完整图输入。

概览独立于原有完整图，不与 `--only-logic`、双版本 Diff 或 `--impact` 混用。
