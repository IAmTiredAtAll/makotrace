# 0.3.0 朋友试用与发布

2026-11-21。本版是早期试用，已准备本地安装包；**尚未上传 PyPI / TestPyPI**。本机为 Windows x64 / CPython 3.9，其他平台没有本轮实机验收。

## 朋友直接试用

解压 `makotrace-0.3.0-windows-trial.zip`，进入该目录。电脑需已有 Python 和 pip。Python 项目无需第三方运行依赖：

```powershell
python -m pip install --no-index --no-deps ./makotrace-0.3.0-py3-none-any.whl
makotrace graph ./examples/calls_demo --out demo.html
makotrace graph "D:/朋友的项目" --out project.html
```

JS / Vue / HTML 内联脚本 / TypeScript / TSX 项目，使用附带的离线 Windows x64 依赖（CPython 3.9–3.13，pip 自动匹配）：

```powershell
python -m pip install --no-index --find-links ./wheelhouse "./makotrace-0.3.0-py3-none-any.whl[js]"
makotrace graph "D:/朋友的项目" --out project.html
```

双击 HTML 后，在左边勾选一个或多个已分析文件，调用关系合并在同一张图里；“整个项目”恢复全部文件。“综合总览”看分布，“可读字号”回到可读大小。函数双击查看生成时的源码。仍可搜索、聚焦一/二跳、切换平行树/局部树/其他布局。

跨平台核心 wheel 为 `py3-none-any`；离线解析器 wheelhouse **只适用于 Windows x64 的 CPython 3.9–3.13**，仅 3.9 实机运行验收。其他系统/解释器需要其匹配的 Tree-sitter wheel；本版没有承诺 CPython 3.14 的 JS extra 可安装。联网环境可让 pip 获取适配依赖：

```sh
python -m pip install "./makotrace-0.3.0-py3-none-any.whl[js]"
```

试用包只有工具、上游解析器 wheel、人工演示项目和说明，未包含 Crystal / 重锋等真实项目导出。生成的 HTML / JSON **内嵌项目源码**，转发前按自己的源码分享范围决定。分析结果是静态关系；未定目标不代表没有调用；JS/TS 暂无数据流分析。

AI 接入口已经包含：`makotrace query`、`makotrace mcp`。后者需在兼容客户端配置启动命令，仅支持文档列出的旧版初始化协议，不会因安装就自动连接当前聊天。

## 本地重建与检查

标准 PyPA 流程（开发机有构建工具时）：

```sh
python -m pip install build twine
python -m build
python -m twine check dist/makotrace-0.3.0*
```

本轮 PyPI 的 pip TLS 下载失败，改用本机 setuptools 82.0.1 的 PEP 517 后端离线构建：

```sh
python -c "import setuptools.build_meta as b; b.build_sdist('dist'); b.build_wheel('dist')"
```

源码发行包包含人工 examples 和回归测试，不包含输出、验收截图、工作区配置或真实项目源码。版本号同时登记在 `pyproject.toml` 和 `src/makotrace/__init__.py`。完整验证证据见 `docs/HTML_ACCEPTANCE.md` 以及 `docs/acceptance/release-0.3.0/report.json`。是否实际运行过 twine 以报告为准。

## 公开上传留到发布步骤

官方参考：[Packaging Python Projects](https://packaging.python.org/en/latest/tutorials/packaging-projects/)。公开发行前需用发布者自己的账户确认包名、项目权限和说明。此次 PyPI 官方 JSON 查询 `makotrace` 返回 404，不代表名称已预留，也不保证未来上传一定可用。

有发布授权和账户后可先上传 TestPyPI，再核对安装，最后上传 PyPI；凭据由发布者在自己的凭据管理环境处理，不放入仓库或聊天。不要把真实项目 HTML 加入发行包。

```sh
python -m twine upload --repository testpypi dist/makotrace-0.3.0*
# 测试及发布确认完成后：
python -m twine upload dist/makotrace-0.3.0*
```

这里只提供操作说明，本轮没有执行上传。
