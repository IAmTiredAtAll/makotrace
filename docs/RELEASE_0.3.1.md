# 0.3.1 试用更新：边上输入/输出与 Vue 基础数据流

2026-11-21。GLM 首版分析器、Codex 复核修正与图形接入。当前版本仍为早期试用，本地发行包已准备；未上传 PyPI / TestPyPI。

## 给朋友安装

解压 `makotrace-0.3.1-windows-trial.zip`，在目录里打开终端。已有 Python + pip 的 Windows x64 CPython 3.9–3.13 可用附带离线依赖：

```powershell
python -m pip install --no-index --find-links ./wheelhouse "./makotrace-0.3.1-py3-none-any.whl[js]"
makotrace graph "D:/朋友的项目" --out project.html
```

只分析 Python 项目可不加 `[js]`。核心 wheel 跨平台，离线 wheelhouse 只含 Windows x64 文件；本轮实际安装验收环境为 CPython 3.9.0 + Edge，其他解释器/平台未实机验收。

先双击 `vue-demo.html` 看跨文件调用、`.value` 和数据关系，或打开 `demo.html` 看 Python 示例。左栏勾选多个文件合并显示。顶部“边上数据”可切自动/全部/隐藏；小图自动标注，大图选中函数后读相关边。边旁的“传入 / 返回式 / 接到”是代码表达式或变量，不是实际运行数值。

打开“显示数据流”可看基础数据关系，“数据传输动画”仅按已有静态数据边示意方向，最多 60 条，不代表实际执行速度和先后。双击函数可读生成时的源码快照。

## 本版实际范围

- Python 既有基础数据流保留；JS/Vue/TS/TSX 新增函数内参数、简单声明/赋值、读引用、return（含箭头隐式返回）、直接调用结果接收、已知调用的基础跨文件传参、显式 `X.value` 读写。
- Spread 展开后的参数位置未知，不强配。回调与父函数隔离，不自动推导闭包来源；形参重赋值保持符号身份，不做 SSA 或分支值合并。
- 返回表达式可能简写，缺失证据标“未分析”，分支候选不保证本次执行。数据关系不是运行时跟踪。
- **未实现**：Vue 模板/跨组件 props/emits/v-model、完整 computed/watch 响应依赖、script setup 顶层散语句、通用对象别名/属性追踪、await/Promise 的完整异步数据语义、网络真实响应值。
- AI 的搜索/符号/源码工具可读同源 io 摘要；路径/邻域工具仍仅遍历调用边，没有专门的数据路径查询。
- 导出 HTML/JSON 内嵌项目源码。朋友 zip 只含工具、官方解析器 wheel 和人工示例，不含真实 Crystal/重锋项目导出。

## 验证和公开发行

测试与构建记录见 `HTML_ACCEPTANCE.md` 的最新集成节、`acceptance/vue-dataflow-20261121/` 和 `acceptance/release-0.3.1/report.json`。PyPA 构建工具网络下载仍受本机 pip TLS EOF 影响，使用已安装 setuptools 后端离线构建；严格元数据和隔离安装已核验，未把未运行的 twine check 宣称为通过。

本轮没有公开上传。公开步骤、PyPI 账户和名称确认参见 [0.3.0 发布说明](RELEASE.md) 与 [PyPA 官方指南](https://packaging.python.org/en/latest/tutorials/packaging-projects/)；不要在聊天或仓库中放 token。上传时请明确选择本版的 wheel/sdist，避免误上传朋友 zip 或旧版本文件。
