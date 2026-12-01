"""Short local descriptions. Authored labels win; inferred names stay identifiable."""
import re

_VERBS = {
    "load": "读取", "read": "读取", "fetch": "获取", "get": "获取", "find": "查找", "search": "搜索",
    "save": "保存", "write": "写入", "store": "保存", "persist": "保存", "update": "更新",
    "create": "创建", "make": "生成", "build": "构建", "generate": "生成", "render": "呈现",
    "draw": "绘制", "paint": "绘制", "filter": "筛选", "select": "选择", "sort": "排序",
    "parse": "解析", "resolve": "解析", "extract": "提取", "collect": "收集", "scan": "扫描",
    "validate": "验证", "check": "检查", "test": "测试", "assert": "检查", "format": "整理",
    "delete": "删除", "remove": "移除", "clear": "清空", "reset": "重置", "add": "添加",
    "insert": "插入", "append": "追加", "merge": "合并", "attach": "关联", "connect": "连接",
    "open": "打开", "close": "关闭", "start": "启动", "stop": "停止", "run": "执行",
    "handle": "处理", "process": "处理", "apply": "应用", "prepare": "准备", "refresh": "刷新",
    "init": "初始化", "initialize": "初始化", "setup": "准备", "compute": "计算", "calculate": "计算",
    "count": "统计", "measure": "测量", "send": "发送", "receive": "接收", "export": "导出",
    "import": "导入", "display": "显示", "show": "显示", "hide": "隐藏", "advance": "推进",
    "move": "移动", "sync": "同步", "summarize": "概括", "convert": "转换", "transform": "转换",
    "choose": "选择", "finish": "完成", "meet": "会见", "chat": "开展交谈", "begin": "开始",
    "ensure": "确保", "normalize": "规范", "bind": "绑定", "dispatch": "分发", "notify": "通知",
}
_WORDS = {
    "user": "用户", "users": "用户", "adult": "成年人", "adults": "成年人", "report": "报告",
    "reports": "报告", "data": "数据", "file": "文件", "files": "文件", "source": "源码",
    "sources": "源码", "graph": "图谱", "node": "节点", "nodes": "节点", "edge": "关系",
    "edges": "关系", "call": "调用", "calls": "调用", "symbol": "符号", "symbols": "符号",
    "name": "名称", "names": "名称", "path": "路径", "paths": "路径", "target": "目标",
    "targets": "目标", "config": "配置", "settings": "设置", "result": "结果", "results": "结果",
    "row": "行", "rows": "行", "text": "文本", "content": "内容", "time": "时间", "state": "状态",
    "cache": "缓存", "snapshot": "快照", "payload": "图谱数据", "html": "页面", "json": "数据",
    "event": "事件", "events": "事件", "input": "输入", "output": "输出", "args": "参数",
    "arguments": "参数", "params": "参数", "parameter": "参数", "label": "说明", "labels": "说明",
    "summary": "摘要", "logic": "逻辑", "tree": "树", "children": "子项", "parent": "父项",
    "list": "列表", "map": "映射", "layout": "布局", "position": "位置", "selection": "选择",
    "selected": "所选", "visible": "可见", "group": "分组", "groups": "分组", "note": "笔记",
    "notes": "笔记", "model": "模型", "component": "组件", "window": "窗口", "view": "视图",
    "key": "键", "value": "值", "values": "值", "error": "错误", "errors": "错误", "all": "全部",
    "current": "当前", "new": "新版", "old": "旧版", "local": "本地", "remote": "远程",
    "function": "函数", "functions": "函数", "return": "返回值", "returns": "返回值",
    "game": "游戏", "story": "剧情", "scene": "场景", "chat": "交谈", "courtyard": "庭院",
    "ceremony": "仪式", "lab": "实验室", "ordinary": "普通", "contact": "联系人", "player": "玩家",
    "item": "条目", "items": "条目", "dialog": "对话", "dialogue": "对话", "screen": "界面",
    "app": "应用", "index": "主界面", "ui": "界面", "utils": "辅助功能", "api": "接口",
}


def _short(text, maximum=90):
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= maximum else text[:maximum - 1] + "…"


def describe(node, language="zh"):
    label = (node.get("labels") or {}).get(language)
    if label:
        return _short(label, 90 if language == "en" else 48), "mako"
    doc = node.get("doc") or ""
    if doc and (bool(re.search(r"[\u3400-\u9fff]", doc)) == (language == "zh")):
        doc = re.sub(r"（[^）]*(?:resolved|unresolved|AST|调用图)[^）]*）", "", doc)
        return _short(doc, 90 if language == "en" else 48), "docstring"
    name = str(node.get("label") or node["id"].split("::")[-1]).split(".")[-1]
    if name in ("main", "__main__"):
        return ("Run the main workflow" if language == "en" else "启动主要处理流程"), "name"
    if name == "__init__":
        return ("Initialize the object" if language == "en" else "初始化对象"), "name"
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    words = re.sub(r"([A-Z])([A-Z][a-z])", r"\1 \2", words)
    parts = re.findall(r"[a-zA-Z]+|[\u3400-\u9fff]+|\d+", words)
    if not parts:
        return ("Perform a supporting operation" if language == "en" else "执行辅助处理"), "name"
    lower = [word.lower() for word in parts]
    if language == "en":
        if re.search(r"[\u3400-\u9fff]", name):
            return "Perform a supporting operation", "name"
        phrase = " ".join(lower)
        if lower[0] not in _VERBS:
            phrase = "Handle " + phrase
        return _short(phrase[0].upper() + phrase[1:]), "name"
    verb = _VERBS.get(lower[0], "处理")
    rest = lower[1:] if lower[0] in _VERBS else lower
    noun = "".join(_WORDS.get(word, word if re.search(r"[\u3400-\u9fff]", word) else "") for word in rest)
    if not noun and lower[0] not in _VERBS:
        control = node.get("control") or {}
        if control.get("if"):
            return "按条件选择处理分支", "structure"
        if control.get("for") or control.get("while"):
            return "执行循环处理", "structure"
        if control.get("return"):
            return "计算并返回处理结果", "structure"
        return "执行辅助处理", "structure"
    if lower[0] == "chat" and "in" in lower and noun:
        return _short("在" + noun + "交谈", 48), "name"
    return _short(verb + (noun or "相关内容"), 48), "name"
