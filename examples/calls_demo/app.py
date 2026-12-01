"""入口模块（calls_demo）：把各模块串起来。

预期调用图行为：
- main → parse_args / make_adult_report   同文件 + from-import → resolved
- main → users.load_users                 import 模块属性跨文件 → resolved
- main → report.render                    局部变量方法          → unresolved
- 模块级 if __name__ 块中的 main(sys.argv) 不记录（模块级调用属已知边界）
"""

import users
from report import make_adult_report


def parse_args(argv):
    """极简参数解析：取第一个参数为数据文件路径。"""
    path = "users.txt"
    if argv:
        path = argv[0]
    return path


def main(argv=None):
    """组装整条流程：解析参数 → 载入 → 报表。"""
    argv = argv or []
    path = parse_args(argv)
    all_users = users.load_users(path)
    report = make_adult_report(all_users)
    return report.render()


if __name__ == "__main__":
    import sys

    main(sys.argv)
