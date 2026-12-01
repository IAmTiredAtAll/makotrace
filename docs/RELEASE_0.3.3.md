# 0.3.3：DS 自举修复与 PyPI 发行

2026-11-22。沿用 0.3.2 查询体验与离线图；DS 实现 Python 相对导入、UTF-8 输出和 BOM，Codex 复核并修正同名包绑定与 argparse 提前报错。

现已公开发布至 [PyPI](https://pypi.org/project/makotrace/0.3.3/)。在线安装（JS / Vue / TS 分析需包含 `js`）：

```powershell
python -m pip install "makotrace[js]==0.3.3"
makotrace --version
makotrace graph "你的项目路径" --out graph.html
```

只分析 Python 可安装 `makotrace==0.3.3`。两份公开安装包与审核包的 SHA256 一致；Windows / Python 3.13 全新环境在线安装和 Python/Vue 冒烟通过，见 [公开发行验收](acceptance/release-0.3.3/PYPI_PUBLICATION.md)。

在 Windows 试用包解压目录离线安装：

```powershell
python -m pip install --no-index --find-links ./wheelhouse "./makotrace-0.3.3-py3-none-any.whl[js]"
makotrace --version
```

核心 Python 3.9+；附带解析器 wheel 适用于 CPython 3.9–3.13 Windows x64，离线试用包实际验收 Python 3.9。无需 PyPI 网络即可离线安装。Git 仍仅本地保存，不创建或推送远端；PyPI 发行独立于 Git 远端。

- 直接相对导入、别名、父包、基本子模块属性和包 __init__ 定义可在已扫描范围内解析；缺失/越界/星号来源未知保留 unresolved，不用同名文件兜底。
- 包内已有函数、类、直接赋值或导入绑定时，不把其属性错误连接到同名子模块；未支持的属性保持未知。完整运行时名字绑定、动态重导出、循环导入不在范围内。
- scan/diff/calls/graph --json 与 query/MCP 机器输出统一 UTF-8；stderr 含 argparse 的提前错误同样 UTF-8。人类 stdout 保持控制台编码策略。
- Python utf-8-sig 文件正常解析，scan_source 只去开头 BOM，语法错误仍记录。目录分析继续跳过 .min.js/.d.ts，保留 assets 中普通业务 JS。
- 0.3.2 的 search、source 定义范围、neighbors/path --limit 保留。Vue mixin/全局注入/完整响应式尚未实现。

测试及发行报告见源码仓库 docs/acceptance/release-0.3.3/；DS 过程记录为 DS_SELF_HOST_RESULT.md，最终集成记录优先于历史“未修/未安装”阶段说明。

用户已授权验收后先存本地 Git、再备份同步 ZCode。同步以同一个已提交版本为准，保留旧分支和输出；同步成功与提交号以实际 sync-report.json 为准，不将安装成功当作源码已同步。
