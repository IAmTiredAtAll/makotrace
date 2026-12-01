# 0.3.5: upstream impact and compact logic output

Release preparation: 2026-11-24. This document describes the distribution; publication is confirmed separately against PyPI.

```sh
python -m pip install --upgrade "makotrace[js]==0.3.5"
makotrace --version
makotrace graph /path/to/project --out project.html
```

Python-only users may omit `[js]`. Python 3.9+ remains supported; optional Tree-sitter grammars are unchanged. Public author attribution remains MakoDev.

## Upstream impact

```sh
makotrace query /path/to/project --action impact --symbol 'lib.py::helper' --hops 2 --limit 10
makotrace query /path/to/project --action impact --symbol 'lib.py::helper' --no-json
makotrace graph /path/to/project --impact 'lib.py::helper' --out impact.html
```

Impact reports bounded upstream call sites, original call-edge IDs, exact callee IDs, distance, arguments, static signature hints and a test-path hint. Default confidence is resolved; use `--confidence all` explicitly to include uncertain targets. Limits may omit callers; truncation is explicit and omitted counts remain unknown when traversal was bounded. This is not a runtime stack or a test coverage report.

Python argument checks account for common default, keyword-only, positional-only and variadic signatures. Dynamic unpacking can be indeterminate. JavaScript argument counts are not treated as hard errors. These hints inherit the static analyzer's modeled targets and signatures, not runtime binding or type-checker guarantees.

## Compact function-to-function evidence

```sh
makotrace graph /path/to/project --only-json --only-logic
makotrace query /path/to/project --action impact --symbol 'lib.py::helper' --only-logic --limit 10
```

The separate `makotrace.logic.v1` format preserves selected call-site identities, arguments, existing parameter maps, receivers, guards, confidence and the original snapshot identity. Function signatures and return-expression candidates are stored once per symbol. Source text, comments and the complete internal data-flow network are omitted.

Missing evidence is distinct from an empty list; ambiguous receivers, return-candidate truncation and selection limits stay explicit. Old diff evidence that was not retained is not replaced with new-version signatures or call content. Return expressions remain candidates, not predicted results.

Compact output can be larger than ordinary impact JSON when it includes additional input/output evidence. There is no token budget or promised compression ratio. It is not an input snapshot for `query --snapshot`.

Only `query --action impact` and JSON graph output support this flag. Combining it with `--no-json`, HTML output or dual-version graph diffs is rejected. The MCP impact tool is available, but compact output has no MCP parameter in this version.

## Python dependency evidence

- Calls in lambda bodies are visible under the nearest named function and carry a deferred-execution note; lambda data-flow bindings are not newly inferred.
- Keyword unpacking preserves the `**` prefix in call and I/O evidence.
- Offline HTML, normal graph JSON and existing query/MCP formats remain available.

Source archives include synthetic contract fixtures and regression tests. Generated project exports, local release reports, credentials and private workspace files are excluded. MIT and bundled third-party license notices remain included.
