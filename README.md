# makoTrace

**Start with ten nodes. Follow the calls. Open the source when you need it.**

Offline code maps for people and AI: call graphs, function diffs and bounded queries for Python, JavaScript and TypeScript.

[简体中文](README.zh-CN.md) · [PyPI](https://pypi.org/project/makotrace/) · [Releases](https://github.com/IAmTiredAtAll/makotrace/releases) · [Feedback](https://github.com/IAmTiredAtAll/makotrace/issues/new/choose)

**License change in 0.4.2** — [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0) permits noncommercial use and covers the organizations listed in the license. For commercial use outside those permissions, [request a separate license](https://github.com/IAmTiredAtAll/makotrace/issues/new?title=Commercial%20license%20request).

[Trace field writes](docs/FIELD_INSPECTOR.md) in JS, TS and Vue. Run `makotrace inspect ./src --field actor.needs.stress --out writes.html` or call `inspect_field` over MCP.

![Chinese overview of the included example: ten visible nodes and expandable branches](docs/images/overview.png)

These Chinese labels come from `mako:` comments in [the example source](examples/overview_demo.py). Grouping runs locally, without a model API or key. Other labels fall back to docstrings, names and structural summaries.

**Try it before installing:** [download the offline demo](https://github.com/IAmTiredAtAll/makotrace/releases/download/v0.3.6/overview-demo.html), then open the downloaded HTML in your browser. It contains only the included synthetic example.

## First map in five minutes

Requires Python 3.9+. Install the tool, download the examples and generate a map:

```sh
python -m pip install --upgrade "makotrace[js]"
git clone https://github.com/IAmTiredAtAll/makotrace.git
cd makotrace
makotrace graph examples/overview_demo.py --overview 10 --out overview.html
```

Open `overview.html`. Expect **12 functions in 11 groups, with 10 nodes on the first page**. Click a branch to expand, use Back to return, or select Evidence to inspect the original source. Adjust the node limit to change page size. Descriptions default to Chinese; add `--language en` for English.

Python-only users can install `makotrace` without `[js]`. The extra installs the JS/TS parsers. No web server or frontend build is required.

## Three things to try

Run these from the cloned repository:

| Your task | Command | Result |
| --- | --- | --- |
| Explore an unfamiliar project | `makotrace graph examples/overview_demo.py --overview 10 --out overview.html` | A bounded tree with expandable branches |
| Find callers before editing | `makotrace query examples/overview_demo.py --action impact --symbol "overview_demo.py::read_users" --hops 1 --limit 5 --no-json` | The call from `create_report` at line 7 |
| Give an AI a small starting map | `makotrace graph examples/overview_demo.py --overview 10 --ai` | Chinese text for the current page, with expansion handles |

Replace the path with your project. For queries, first find the exact symbol ID with `--action search --text NAME`.

![Recorded interaction: overview, expanded branch, source evidence, back to the project](docs/images/overview-walkthrough.gif)

For the full call map: `makotrace graph /path/to/project --out project.html`.

## Guides and feedback

- [AI quickstart: copyable prompt, CLI queries and optional MCP](docs/AI_USAGE.md)
- [Overview and mako annotations](docs/OVERVIEW.md)
- [Command reference and analysis boundaries](README_PYPI.md)
- [Licensing changes in 0.4.2](docs/RELEASE_0.4.2.md)
- [What changed in 0.4.1](docs/RELEASE_0.4.1.md)
- [Report a bug or request a feature](https://github.com/IAmTiredAtAll/makotrace/issues/new/choose)
- [Contribute code, docs or a small reproduction](CONTRIBUTING.md)

<details>
<summary>Before sharing an export</summary>

Full HTML/JSON exports embed source snapshots. Share them with recipients allowed to see that source. AI overview output contains a bounded page rather than the full source snapshot. Results describe static relationships; conditional, external and unresolved calls remain visible. See the command reference for analysis boundaries. This early preview is primarily tested on Windows and Edge.

</details>

## Licensing

The [license](LICENSE) expressly permits use by charitable organizations, educational institutions, public research organizations, public safety or health organizations, environmental protection organizations and government institutions, regardless of funding source or related obligations.

Earlier releases through 0.4.1 retain their original MIT terms. Bundled Cytoscape.js and Dagre retain their own licenses. GitHub issues are public. Share only a brief, non-confidential summary when requesting a license.
