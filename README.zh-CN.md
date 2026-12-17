# makoTrace

**先看十个节点，再顺着调用找下去，需要时展开源码。**

给人和 AI 使用的离线代码地图：支持 Python、JavaScript、TypeScript 的调用关系、函数变化和有限范围查询。

[English](README.md) · [PyPI](https://pypi.org/project/makotrace/) · [版本下载](https://github.com/IAmTiredAtAll/makotrace/releases) · [反馈问题](https://github.com/IAmTiredAtAll/makotrace/issues/new/choose)

**0.4.2 许可变更**　[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0) 允许非商业用途，并保留条款列明的机构例外。超出许可范围的商业使用须事先[另行取得授权](https://github.com/IAmTiredAtAll/makotrace/issues/new?title=Commercial%20license%20request)。

**[字段检查器](docs/FIELD_INSPECTOR.md)**。用 `makotrace inspect ./src --field actor.needs.stress --out writes.html` 查看 JS、TS 和 Vue 中的直接写入，也可以通过 MCP 的 `inspect_field` 分页查询。

![中文概览：最多十个节点，可展开分支、查看源码依据](docs/images/overview.png)

图中的说明来自[示例代码](examples/overview_demo.py)里的 `mako:` 注释。分组在本地完成，不需要模型 API 或密钥；其他描述依次采用 docstring、函数名或结构摘要。

**先点开试试：**[下载离线演示](https://github.com/IAmTiredAtAll/makotrace/releases/download/v0.3.6/overview-demo.html)，下载后双击 HTML 即可。演示只包含仓库里的人工示例，不需要先安装工具。

## 五分钟生成第一张图

需要 Python 3.9 或以上。安装工具、下载示例，再生成概览：

```sh
python -m pip install --upgrade "makotrace[js]"
git clone https://github.com/IAmTiredAtAll/makotrace.git
cd makotrace
makotrace graph examples/overview_demo.py --overview 10 --out overview.html
```

双击 `overview.html`。你应该看到：**12 个函数，归为 11 组，第一页显示 10 个节点**。

- 点分支名称展开，用“返回上层”回去。
- 点“依据”查看原始函数、文件位置和源码。
- 修改“节点上限”，控制每页显示多少内容。

只分析 Python 时，可安装 `makotrace`，省略 `[js]`；额外的 `[js]` 会自动安装 JS/TS 解析器。生成的图离线可用，无需启动服务器。

## 三个可以立即试的用途

以下命令在克隆后的仓库目录运行。

**接手陌生项目：先看一张小地图。**

```sh
makotrace graph examples/overview_demo.py --overview 10 --out overview.html
```

先看到读取资料、整理名单、保存报告等分支，再按需展开。把路径换成自己的项目即可。

**准备改函数：先查谁调用了它。**

```sh
makotrace query examples/overview_demo.py --action impact --symbol "overview_demo.py::read_users" --hops 1 --limit 5 --no-json
```

示例会列出第 7 行 `create_report` 的调用。查其他函数时，先用 `--action search --text 名称` 找到真实的完整符号 ID。

**让 AI 接着看：复制当前页的小概览。**

```sh
makotrace graph examples/overview_demo.py --overview 10 --ai
```

输出默认中文，包含继续展开的标识。更多方式见 [AI 上手指南](docs/AI_USAGE.md)。

![实际操作：查看概览、展开分支、读取源码依据、返回项目](docs/images/overview-walkthrough.gif)

## 继续阅读与反馈

- [概览、分组与 mako 注释](docs/OVERVIEW.md)
- [完整命令参考与分析范围（英文）](README_PYPI.md)
- [0.4.2 许可变更](docs/RELEASE_0.4.2.md)
- [0.4.1 更新内容（英文）](docs/RELEASE_0.4.1.md)
- [遇到问题或有想法](https://github.com/IAmTiredAtAll/makotrace/issues/new/choose)
- [贡献代码、文档或最小复现](CONTRIBUTING.md)

<details>
<summary>分享导出文件前的小提示</summary>

完整 HTML/JSON 会内嵌源码快照，分享对象应有权限阅读对应代码。AI 概览只输出当前页，不带全仓源码。图描述的是静态关系，条件调用、外部调用和未定目标保留标记。当前为早期预览，主要在 Windows 和 Edge 上验证。

</details>

## 许可与商用授权

[许可全文](LICENSE)明确允许慈善组织、教育机构、公共研究机构、公共安全或卫生健康组织、环保组织和政府机构使用，不受资金来源或相应资助义务影响。

0.4.1 及更早发布的版本继续适用原 MIT 许可。内置的 Cytoscape.js 和 Dagre 保留各自的许可。申请商用授权时，GitHub 议题只需简述用途，请勿公开敏感信息。
