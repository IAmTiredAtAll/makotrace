# makoTrace 0.4.1

Find direct writes to an exact field path in JavaScript, TypeScript and Vue.

```sh
python -m pip install -U "makotrace[js]"
makotrace inspect ./src --field actor.needs.stress --out writes.html
makotrace query ./src --action field --field actor.needs.stress --limit 10
```

- Open the offline HTML report to filter writes, review source and check operations such as subtracting a negative number. Choose a new output filename.
- Use the MCP tool `inspect_field` with `field`, `limit` and `offset` to page through matching evidence. Run `refresh_project` after edits.
- See possible numeric changes, bounds and supported JSON lookups. Call returns are shown separately from the full expression. Unknown values stay explicit.

The analysis does not execute the project. It cannot resolve arbitrary aliases or dynamic property names. Reports include source excerpts. Review them before sharing.