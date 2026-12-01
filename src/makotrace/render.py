"""独立交互式 HTML 渲染（Week 3 核心）。

对应 Notion Week 3 验收：
- Cytoscape.js 有向图，缩放/拖动/适配；资源全部内嵌，双击离线可开
- 悬停节点：参数、控制结构（if/for/while/return 简化示意）、说明
- 悬停连线：可信度、实参表达式、调用行号、解析说明
- Diff 模式：新增绿 / 修改黄 / 删除红，删除节点与边保留对照
- 点击节点高亮上下游（P1 顺手实现），再点取消；未定目标可开关
"""

from __future__ import annotations

import html as html_mod
import json
from pathlib import Path
from string import Template
from typing import Any, Dict, Optional

_ASSET_DIR = Path(__file__).parent / "assets"


class _Tpl(Template):
    """自定义定界符 @@，避免与 JS 模板字符串 ${} 和 CSS 花括号冲突。"""

    delimiter = "@@"


_TEMPLATE = _Tpl((_ASSET_DIR / "explorer.html.tmpl").read_text(encoding="utf-8"))


def render_html(payload: Dict[str, Any], title: Optional[str] = None) -> str:
    """把 payload 渲染成单文件交互式 HTML（Cytoscape 全量内嵌，离线可开）。"""
    if title is None:
        meta = payload.get("meta", {})
        title = f"{meta.get('root', 'makoTrace')} 逻辑图"
    cytoscape_js = "/*\n" + (_ASSET_DIR / "cytoscape-LICENSE.txt").read_text(encoding="utf-8") + "\n*/\n" + (_ASSET_DIR / "cytoscape.min.js").read_text(encoding="utf-8")
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    data_json = data_json.replace("</", "<\\/")   # 防止字符串里出现 </script> 截断
    html = _TEMPLATE.substitute(
        TITLE=html_mod.escape(title),
        CYTOSCAPE=cytoscape_js,
        DATA=data_json,
        CSS=(_ASSET_DIR / "explorer.css").read_text(encoding="utf-8"),
        APP=(_ASSET_DIR / "explorer.js").read_text(encoding="utf-8"),
        AXIS=(_ASSET_DIR / "flow_axis.js").read_text(encoding="utf-8"),
        FOREST=(_ASSET_DIR / "parallel_forest.js").read_text(encoding="utf-8"),
        BOOK=(_ASSET_DIR / "textbook.js").read_text(encoding="utf-8"),
        ATLAS=(_ASSET_DIR / "project_atlas.js").read_text(encoding="utf-8"),
        DAGRE="\n".join((_ASSET_DIR / name).read_text(encoding="utf-8") for name in
                        ("dagre-LEGAL.txt", "dagre.min.js")),
    )
    return html


def write_html(payload: Dict[str, Any], out_path: Path, title: Optional[str] = None) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_html(payload, title), encoding="utf-8")
    return out_path


def render_overview_html(model, limit=10, language="zh", focus="project", title="逻辑概览"):
    from .overview import project_overview
    view = project_overview(model, limit, language, focus)
    encode = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    template = _Tpl((_ASSET_DIR / "overview.html.tmpl").read_text(encoding="utf-8"))
    return template.substitute(TITLE=html_mod.escape(title), LANG="zh-CN" if language == "zh" else "en",
        CSS=(_ASSET_DIR / "overview.css").read_text(encoding="utf-8"), MODEL=encode(model),
        SETTINGS=encode({"limit": limit, "language": language, "focus": view["focus"]}),
        SCRIPT=(_ASSET_DIR / "overview.js").read_text(encoding="utf-8"))


def write_overview_html(model, out_path, **options):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_overview_html(model, **options), encoding="utf-8")
    return out_path
