"""Display-only mako comments, read from embedded sources without executing them."""
from __future__ import annotations

import io
from pathlib import Path
import re
import tokenize


def _comments(text, file):
    if Path(file).suffix.lower() == ".py":
        try:
            for tok in tokenize.generate_tokens(io.StringIO(text.lstrip("\ufeff")).readline):
                if tok.type == tokenize.COMMENT:
                    yield tok.start[0], tok.end[0], tok.start[1], tok.string[1:].strip()
        except (tokenize.TokenError, IndentationError):
            return
    else:
        from .js_adapter import extract_script_blocks
        from .js_parser import comment_spans
        from .scanner import _LANG_EXTS
        lang = _LANG_EXTS.get(Path(file).suffix.lower())
        if lang not in ("js", "ts", "tsx", "vue", "html"):
            return
        for source, base, script_lang in extract_script_blocks(text, lang):
            for start, end, column, comment in comment_spans(source, script_lang):
                yield start + base - 1, end + base - 1, column, comment


def attach_annotations(payload):
    """Attach tagged comments to the next adjacent definition or innermost owner.

    `mako: text`, `mako: zh: text`, `mako: en: text` are literal display text.
    No directive changes analysis, fingerprints, confidence or graph membership.
    """
    for version, files in (payload.get("sources") or {}).items():
        for file, source in files.items():
            nodes = [n for n in payload["nodes"] if n.get("file") == file
                     and (n.get("status") == "removed") == (version == "old")]
            if not nodes or "mako:" not in source:
                continue
            lines = source.splitlines()
            for start, end, column, comment in _comments(source, file):
                for offset, line in enumerate(comment.splitlines()):
                    line = line.strip().lstrip("*").strip()
                    match = re.fullmatch(r"mako:\s*(?:(zh|en)\s*[:=]\s*)?(.+)", line)
                    if not match:
                        continue
                    lang, text = match.groups()
                    lang = lang or ("zh" if re.search(r"[\u3400-\u9fff]", text) else "en")
                    next_nodes = [n for n in nodes if n.get("lineno", 0) > end and n["lineno"] <= len(lines)
                                  and column <= len(lines[n["lineno"] - 1]) - len(lines[n["lineno"] - 1].lstrip())
                                  and all(not s.strip() or s.lstrip().startswith(("#", "//", "@"))
                                          for s in lines[end:n["lineno"] - 1])]
                    if next_nodes:
                        owner = min(next_nodes, key=lambda n: (n["lineno"], n.get("end_lineno", 0)))
                    else:
                        owners = [n for n in nodes if n.get("lineno", 0) <= start <= n.get("end_lineno", 0)]
                        if not owners:
                            continue
                        owner = min(owners, key=lambda n: (n["end_lineno"] - n["lineno"], -n["lineno"]))
                    note = {"text": text.strip(), "language": lang, "lineno": start + offset}
                    notes = owner.setdefault("annotations", [])
                    if note not in notes:
                        notes.append(note)
                    owner.setdefault("labels", {}).setdefault(lang, text.strip())
    return payload
