# Contributing / 参与贡献

Small reproductions, clearer docs and fixes are welcome. [Open an issue](https://github.com/IAmTiredAtAll/makotrace/issues/new/choose) or send a focused pull request. 中文和 English 都可以。

## Report a problem

Include your makoTrace and Python versions, operating system, exact command, expected result and actual result. A small synthetic Python/JS/TS/Vue file helps reproduce incorrect graph edges or labels. Generated HTML embeds source, so use a minimal example instead of a private project export.

For a feature request, describe your task, current steps and desired result.

## Work locally

```sh
git clone https://github.com/IAmTiredAtAll/makotrace.git
cd makotrace
python -m venv .venv
```

Activate the environment:

```powershell
# Windows PowerShell
.venv\Scripts\Activate.ps1
```

```sh
# macOS / Linux
source .venv/bin/activate
```

Install and run the Python suite:

```sh
python -m pip install ".[js]"
python -m unittest discover -s tests
```

After package changes, reinstall before checking installed CLI behavior. Alternatively, set `PYTHONPATH=src` using your shell to run source tests. Browser checks in `tests/ui_*.cjs` require Node.js, Playwright Core, Edge and generated fixtures; they run separately from the Python suite.

Explain the before/after behavior and how you checked it. Add regression coverage for parsing or resolution changes. Preserve conditions, confidence and unknown values when modifying analysis output.

## 中文

欢迎最小复现、文档改进和修复，不必先实现完整功能。报告问题时附上版本、系统、命令、预期和实际结果；解析问题尽量用几行人工代码复现。功能建议请说清楚想完成什么任务、目前怎么做，以及希望少掉哪几步。
