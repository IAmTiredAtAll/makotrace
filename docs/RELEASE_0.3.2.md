# 0.3.2：DS 查询体验修正

2026-11-21。沿用 0.3.1 的离线图、基础数据流和静态分析边界，不增加解析依赖，未上传 PyPI。

解压本版 Windows 试用包，在解压目录中离线安装并检查：

```powershell
python -m pip install --no-index --find-links ./wheelhouse "./makotrace-0.3.2-py3-none-any.whl[js]"
makotrace --version
makotrace query --help
```

Python 及离线依赖范围与 [0.3.1](RELEASE_0.3.1.md) 相同。实际验收 Python 3.9 x64；离线解析器附 CPython 3.9–3.13 Windows x64 wheel。

- search 默认仅真实 function/method/class 定义；查未知目标用 --kind ghost，数据用 --kind var/param/attr/ret，全部用 --kind all。未知目标仍存在图中，未删除。
- CLI neighbors --limit N 等价同时指定 --max-nodes N --max-edges N，N 为 1–200；path --limit N 等价 --max-visited N，N 为 1–10000，表示搜索预算，绝非路径跳数。不能同时传别名和对应精确上限；MCP 仍使用精确参数。
- source 默认按当前定义行号裁剪。--max-lines/--max-chars 可继续分页；读到定义末尾不再以相邻函数作为下一页。需要上下文请加 --scope file。旧版坐标/定义范围缺失时明确回退到文件上下文。同一行多定义可能共享文字，当前模型没有定义列范围。
- E 盘完整源码、测试、文档及本地发行物已准备，默认安装已升级；旧 ZCode 仓库的整仓同步被自动审批拒绝，尚未写入，需要用户明确授权。拟同步内容和备份/重建要求见源码仓库 docs/ZCODE_SYNC_REVIEW.md，不能只改旧仓库版本号。

此前 0.3.1 的原始测试报告保持不变，新验证另存。Vue mixin/全局注入、模板和完整响应式传播未因此实现，unresolved 表示观察到调用但不能确定目标。模型实际接入和源码分享仍由承载它的客户端决定。
