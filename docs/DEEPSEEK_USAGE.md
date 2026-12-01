# 给 DS（DeepSeek）用：先找关系，再读相关代码

适用于 0.3.3。包本身不绑定哪家模型，不需要模型 API key。让 DS 所在的编程工具调用本地命令即可；前提是该工具已配置好 DS，并允许它操作你的项目。**验证的是这些本地接口，没有登录、配置或实连 DS 账户。**

## 在 ZCode 等编程工具中

先安装朋友试用包。**先在准备使用它的同一个终端检查入口**，不能只看某份仓库里的版本号：

```powershell
makotrace --version
python -m pip show makotrace
python -c "import makotrace; print(makotrace.__file__)"
makotrace query --help
```

第一项应显示 `makotrace 0.3.3`，最后一项应显示查询帮助。如果 pip 显示旧版或 editable 指向旧 ZCode 副本，先从解压后的试用目录离线安装：

```powershell
python -m pip install --no-index --find-links ./wheelhouse "./makotrace-0.3.3-py3-none-any.whl[js]"
```

再检查一次。若 `python -m makotrace.cli --version` 与 `makotrace --version` 不一致，说明终端找到了另一份命令；可先用前者替换下文的 `makotrace`，并核对 `Get-Command makotrace -All`。保留旧副本开发是可以的，重新 editable 安装旧目录会再次切回旧实现。

此前默认 Python 3.9 的旧 editable 登记已改为本地 wheel 安装，0.3.1/0.3.2 实测记录分别在仓库 docs/acceptance/local-install-20261121/ 与 docs/acceptance/query-0.3.2/。2026-11-22 用户授权先存本地 Git 再备份同步，0.3.3 加入 DS 的相对导入、机器输出 UTF-8 和 BOM 修复，另有独立复核反例。最终安装/同步状态以 docs/acceptance/release-0.3.3/ 的实际报告为准，不代表其他电脑自动升级。

确认入口后，打开你想分析的项目，再把下面这段话发给 DS：

> 本机已安装 makotrace。请先为当前项目生成一份放在项目目录外的 HTML 图快照；后续用 makotrace query 的 --snapshot 查询它。先看 summary，按我问题中的函数/文件名做 search，再用完整符号 ID 查 symbol、neighbors 和 source。先只查相关函数，不把整仓源码一次全读。symbol 的调用边有 io 摘要，可看传入实参、返回式候选和接收变量；保留未知目标、条件、外部标记及简写/截断说明。返回式是静态证据，不是运行时值。需要最新代码时重新生成快照。

例如项目在 `D:/work/project`，快照放 `D:/maps/project.html`：

```powershell
makotrace graph "D:/work/project" --out "D:/maps/project.html"
makotrace query "D:/maps/project.html" --snapshot --action summary
makotrace query "D:/maps/project.html" --snapshot --action search --text save
makotrace query "D:/maps/project.html" --snapshot --action symbol --symbol "app.py::main"
makotrace query "D:/maps/project.html" --snapshot --action neighbors --symbol "app.py::main" --hops 2
makotrace query "D:/maps/project.html" --snapshot --action source --symbol "app.py::main"
```

示例符号 ID 要替换为搜索返回的真实 ID。快照放在分析目录外，避免后续把生成图又当作项目 HTML 分析。HTML 文件通过 --out 写入 UTF-8，无需重定向 JSON。query 每次重新读取快照；持续多次查询可由兼容客户端使用 MCP 常驻加载。

0.3.2 默认 search 只找真实函数/方法/类定义，找全部符号加 --kind all，找未知目标加 --kind ghost，找变量加 --kind var。source 默认只返回所选定义的行范围；要读相邻文件上下文加 --scope file，长函数用 --max-lines/--max-chars 和返回的续读坐标分页。若没有定义坐标则明确回退，不能假定返回的是独立函数。

neighbors 可用 --max-nodes/--max-edges 分别限制；CLI 简写 --limit N 同时限制两者。path 使用 --max-visited 控制搜索预算，CLI --limit N 是其别名，**不是路径长度**。不要把别名与对应精确参数混传。MCP 工具仍用原精确参数。

### 两种 JSON 输出的区别

`calls --json` 是原始分析结果，带 `data_summary`、`data_nodes/data_edges`；它不带展示层派生的调用 `io` 摘要。`graph --json` 才是与 HTML 完全同源的 payload，调用边有 `io`。`query symbol` 的出入调用边也带同一摘要。旧 HTML 不会因安装升级而补出原本没采到的数据流，需要重新生成快照。

## MCP 是可选入口

若承载 DS 的客户端支持本包列出的旧握手版 MCP stdio，可让它启动：

```powershell
makotrace mcp "D:/maps/project.html" --snapshot
```

当前支持的握手版本到 2025-11-25，不支持 2026-07-28 无状态协议；不同客户端兼容性需实测。没有修改 ZCode 或其他客户端配置。不能仅因服务启动就说 DS 已连上。

## 如果只用普通网页聊天

网页对话不能因为装了这个包就自动读取你的本地项目。可以把工具查询出的相关函数/局部关系结果复制给 DS；是否能上传某种文件取决于网页本身。本工具没有代你上传或发送项目源码。

## 它能帮 DS 做什么

- 找到跨文件函数、谁调用谁、对应源码，以及调用边的静态输入/返回/接收摘要。
- 减少无关文件的读取，按跳数/条数/行数限制结果；本轮没有做 DS 的 token 节省比例或回答准确率对照实验。
- **尚未提供专门的数据路径查询工具**。AI 的 neighbors/path 遍历调用边；完整数据证据在统一 graph JSON 的 data_nodes/data_edges 中。JS/Vue/TS 支持的是函数内基础静态数据流，不是完整响应式传播和运行回放。

导出图和 JSON 包含源码快照；查询结果也可能包含源码。交给在线模型前按自己的项目分享范围处理。
