# makoTrace

<!-- mcp-name: io.github.IAmTiredAtAll/makotrace -->

Static call graphs, basic data flow, function-level diffs and bounded AI queries. Generate a **single offline HTML** to explore a project with search, multi-file selection, a merged graph and embedded source.

**License change in 0.4.2** — [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0) permits noncommercial use and covers the organizations listed in the license. For commercial use outside those permissions, [request a separate license](https://github.com/IAmTiredAtAll/makotrace/issues/new?title=Commercial%20license%20request).

**Field inspector** Use `makotrace inspect PATH --field actor.needs.stress --out writes.html` to review direct JS/TS/Vue field writes offline. Use `query PATH --action field --field actor.needs.stress` or MCP `inspect_field` for paginated evidence. Static numeric hints assume numeric inputs and precede any clamping.

Python 3.9+. Python analysis uses the standard library. JavaScript, Vue, HTML scripts, TypeScript and TSX use optional Tree-sitter grammars.

## Install

For a published version:

```sh
python -m pip install "makotrace[js]"
```

For a downloaded wheel:

```sh
python -m pip install "./makotrace-0.4.2-py3-none-any.whl[js]"
```

Python-only projects can omit `[js]`. The wheel itself is platform independent; optional parser wheels depend on platform availability. No CDN, running web server, API key or frontend build is required to open the generated HTML.

The `[js]` extra automatically installs `tree-sitter` (parser engine), `tree-sitter-javascript` (JavaScript and Vue script grammar), and `tree-sitter-typescript` (TypeScript and TSX grammar). They do not need to be installed separately.

## Try your project

```sh
makotrace graph /path/to/project --out project.html
makotrace graph /path/to/new --diff /path/to/old --out changes.html
makotrace graph /path/to/project --diff-git HEAD~1 --out changes.html
```

Open the HTML in a browser. Check one or several analyzed files to merge them in the same graph; select the whole project to restore all files. Search functions, inspect one/two-hop neighborhoods, hover call conditions and double-click for source. Use the overview and readable-scale buttons to navigate large graphs.

The default graph uses text labels, small nodes, directed branches and separated call regions. Other layouts and a function-local tree are available. This does not guarantee a crossing-free graph or readable labels for hundreds of nodes fitted onto one screen.

## AI and machine-readable output

```sh
makotrace graph /path/to/project --json > graph.json
makotrace query graph.json --snapshot --action search --text save
makotrace query graph.json --snapshot --action search --text sve --fuzzy
makotrace query graph.json --snapshot --action neighbors --symbol 'app.py::main'
makotrace query graph.json --snapshot --action source --symbol 'app.py::main'
makotrace query graph.json --snapshot --action impact --symbol 'app.py::helper' --limit 10
makotrace query graph.json --snapshot --action impact --symbol 'app.py::helper' --only-logic --limit 10
makotrace graph /path/to/project --only-json --only-logic
makotrace mcp graph.json --snapshot
```

The read-only MCP stdio server exposes summary, search, symbol details, bounded neighborhoods, upstream impact, directed shortest call paths, field writes, source paging and explicit refresh. It supports the legacy initialization protocols through **2025-11-25**; it does not implement the 2026-07-28 stateless protocol. A client must be configured to launch the command. Starting the server alone does not connect it to an AI conversation.

Search defaults to function/method/class definitions; use `--kind all` or an explicit data/ghost kind for other symbols. Source defaults to the definition's line range; use `--scope file` for neighboring context. CLI `neighbors --limit N` bounds both nodes and edges; `path --limit N` bounds visited nodes, not path length. MCP uses the explicit `max_nodes`, `max_edges` and `max_visited` arguments.

Version 0.3.6 adds optional ordered-subsequence search: CLI `--fuzzy` or MCP `find_symbols` with `fuzzy: true`. Substring results come first, then fuzzy function-name matches, then path-only matches; each result carries `match: substring` or `match: fuzzy`. The HTML search adds fuzzy results automatically, marks them with `≈` and applies the same matching rule to its search-only filter. Field text is matched separately. HTML explanations are available through circular question marks on hover or keyboard focus.

Python relative imports are matched within the scanned files, including parent packages and basic submodule imports. Missing targets stay unresolved. JSON commands and stderr use UTF-8 on Windows; UTF-8 BOM input is accepted. Dynamic reexports, complete import binding and runtime execution are outside this preview's scope.

The graph JSON includes data edges and call-edge input/output summaries. MCP path/neighborhood tools currently traverse call edges, not data paths.

Version 0.3.5 adds upstream `impact` queries with call-site locations, static Python signature hints and test-path hints. Use `--no-json` for a terminal summary. `--limit` bounds both nodes and call sites; it is not a token budget. Indirect callers and unresolved calls can remain outside the default resolved scope. A test-path hint is not test coverage.

`--only-logic` emits a separate `makotrace.logic.v1` document: deduplicated symbols and return-expression candidates, per-call arguments, existing parameter maps, receivers, conditions, confidence and truncation metadata. It omits embedded source, comments and the full function-local data network. It does not guarantee a smaller response than ordinary impact JSON, which carries less input/output evidence. Unknown values and incomplete old-version evidence stay explicit. Compact output is not a full graph snapshot and cannot be reopened with `query --snapshot`.

In this preview, `--only-logic` supports `query --action impact` and `graph --json` / `graph --only-json`. It cannot be combined with `--no-json`, dual-version graph diffs or HTML output. MCP has the impact tool but no compact-output parameter. `--only-json` selects JSON output; it does not itself reduce the data.

Python calls inside lambdas are attributed to the nearest named function with a deferred-execution note. This records a static dependency, not a claim that creating the lambda executes its body. Python `**values` arguments retain their unpacking syntax.

The same query layer can scan a project directly or read a makoTrace JSON/offline HTML snapshot. No arbitrary file-read or source-execution tool is exposed.

## Natural-language overview

```sh
makotrace graph /path/to/project --overview 10 --out overview.html
makotrace graph /path/to/project --overview 10 --ai
makotrace graph /path/to/project --overview 10 --only-json
```

`--overview` defaults to ten visible tree nodes, including roots and fold markers; set 1–100. Both the offline page and AI text/JSON default to Chinese; `--language en` is optional. Local grouping condenses cycles and linear calls, organizes independent roots by file, and preserves references, conditions and expansion handles. Click to drill down or inspect source evidence. Tagged `mako:` comments supply authored labels; otherwise descriptions use docstrings, function names or neutral structural summaries. No model service is called. AI output sends only the current page; the offline HTML retains the full reading model for expansion. See `docs/OVERVIEW.md` in the source archive.

## Limits to understand

- Results are static relationships, not execution traces, timing or proof that a conditional path can run. `resolved`, `possible`, `unresolved`, `external` and guards remain explicit.
- Dynamic targets can remain unresolved. Unresolved does not mean no call. Python and JavaScript/TypeScript support basic function-local data flow: parameters, simple assignments, returns, direct-call receivers and known cross-file parameter passing. Vue supports explicit `.value` reads/writes. Full reactive dependencies, templates, props/emits/v-model, script-setup top-level statements and complete async data semantics are not implemented. Particle animation uses existing static data edges.
- **HTML and JSON exports contain source snapshots.** Share them only when you intend to share those sources. Public distribution archives contain the tool and synthetic examples, not generated project exports.
- Diff keeps new/old snapshots separate. Old coordinates of still-existing functions may be unavailable and are reported as unknown by the AI source reader.
- Windows and desktop Edge are the primary tested environment. Other operating systems/browsers are not comprehensively verified. This is not a security scanner.

## Licensing

The [license](https://polyformproject.org/licenses/noncommercial/1.0.0) expressly permits use by charitable organizations, educational institutions, public research organizations, public safety or health organizations, environmental protection organizations and government institutions, regardless of funding source or related obligations.

Earlier releases through 0.4.1 retain their original MIT terms. Bundled Cytoscape.js and Dagre retain their own licenses. GitHub issues are public. Share only a brief, non-confidential summary when requesting a license.
