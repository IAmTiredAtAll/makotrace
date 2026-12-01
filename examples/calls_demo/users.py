"""用户数据加载与筛选（calls_demo）。

预期调用图行为：
- load_users / find_adults / filter_users 为顶层函数，可被同文件与跨文件 resolved 引用
- filter_users 中的 predicate(u) 是参数函数调用 → unresolved（不假装确定）
"""

def load_users(path):
    """读取用户列表，每行「名字,年龄」。"""
    users = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            name, _, age = line.partition(",")
            users.append((name.strip(), int(age)))
    return users


def find_adults(users, min_age=18):
    """筛出年龄不小于 min_age 的用户名。"""
    matched = []
    for name, age in users:
        if age >= min_age:
            matched.append(name)
    return matched


def filter_users(users, predicate):
    """按外部传入的条件函数筛选（参数函数：调用图标 unresolved）。"""
    result = []
    for u in users:
        if predicate(u):
            result.append(u)
    return result
