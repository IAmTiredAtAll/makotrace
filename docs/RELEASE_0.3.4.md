# 0.3.4：作者署名与安装说明

2026-11-22。包元数据的公开作者统一使用 MakoDev。公开 README 补充说明 `[js]` 会自动安装 tree-sitter、tree-sitter-javascript、tree-sitter-typescript，无需分别安装。

分析器、查询接口、图布局和前端资源沿用 0.3.3，没有功能变更。0.3.4 安装命令在该版本上传 PyPI 后可用：

```powershell
python -m pip install "makotrace[js]==0.3.4"
makotrace --version
makotrace graph "你的项目路径" --out graph.html
```

发行检查包括 wheel / sdist 全文隐私扫描、Author=MakoDev、严格元数据校验、与 0.3.3 的代码资源比对，以及隔离安装冒烟。公开发布是否完成以 PyPI 查询及实际验收回执为准；本文件随包打入，不能据此推断已经上传。
