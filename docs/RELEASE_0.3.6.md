# 0.3.6: natural-language overview, fuzzy search and compact help

Release candidate prepared: 2026-12-01. Publication status is recorded separately after upload verification.

`graph --overview 10` generates a dedicated natural-language tree with at most ten visible nodes per view. `--ai` returns the same tree as short text; `--only-json` returns the bounded `makotrace.overview.v1` page. Both default to Chinese. Cycles and linear calls are grouped locally, independent roots are organized by source file, and fold/reference nodes support bounded navigation. The offline page includes source evidence and an AI-copy action. Optional `--language en` changes description language.

Tagged `mako:` comments in Python and JS/TS/Vue scripts now become node `annotations` and `labels`. Overview descriptions prefer these labels, then docstrings, then local name/structure templates. No model service is called. Comments do not change graph membership or structural fingerprints. See `OVERVIEW.md` and `examples/overview_demo.py`.

```sh
python -m pip install --upgrade "makotrace[js]==0.3.6"
makotrace --version
makotrace graph /path/to/project --out project.html
makotrace query /path/to/project --action search --text sve --fuzzy
```

CLI search accepts `--fuzzy`; MCP `find_symbols` accepts `fuzzy: true`. Their default remains substring search. HTML search automatically adds ordered-subsequence matches after substring matches and marks them with `≈`. Fuzzy function-name matches rank before path-only matches; fields are scored separately rather than concatenated. Equal scores use symbol IDs for stable ordering. The HTML search-only filter also retains fuzzy results.

Search results include a `match` field (`substring` or `fuzzy`), and query responses expose `total_substring` and `fuzzy`. Pagination applies after ranking. Fuzzy matching requires characters in order; spelling edits and semantic search are outside this implementation.

Offline HTML moves explanatory caveats for entry candidates, the flow axis, parallel trees, animation, function reading and edge data into small circular question marks. Hover or keyboard focus reveals the explanation; Escape dismisses it. Counts, filtering state and actionable messages remain visible.

Tooltips use plain text in a shared viewport-positioned layer, so sidebar scrolling does not clip them. Keyboard focus has a visible outline. The edge-data help stays beside its footer status and hides with it in function reading mode.

This update retains the 0.3.5 analyzer, upstream impact queries and `makotrace.logic.v1` output. Regenerate existing HTML exports to receive the new interface. Python 3.9+, optional JavaScript dependencies, MIT licensing and public author MakoDev are unchanged.

JavaScript expression summaries now preserve grouping for mixed operators, including `(value ?? 0) + 1`, so displayed call arguments and return expressions keep their meaning. Simple conditional expressions retain their operands.

`scan` explicitly handles its Python-only boundary: non-Python files point users to `calls`, `graph` or `query`; mixed directories report skipped JS/TS/Vue files. Actual scan errors return exit code 1, while skip notices alone retain exit code 0.
