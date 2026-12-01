"""报表生成（calls_demo）：演示类内调用与跨文件导入解析。

预期调用图行为：
- make_adult_report → find_adults     from-import 跨文件 → resolved
- make_adult_report → Report          本地类构造        → resolved（指向类符号）
- report.add_row / report.render      局部变量方法调用   → unresolved（对象来源属数据流）
- Report.add_row 中的 self.rows.append → unresolved
"""

from users import find_adults


class Report:
    """极简报表：标题 + 行。"""

    def __init__(self, title):
        self.title = title
        self.rows = []

    def add_row(self, text):
        self.rows.append(text)
        return self

    def render(self):
        lines = [self.title]
        for row in self.rows:
            lines.append("- " + row)
        return "\n".join(lines)


def make_adult_report(users):
    """生成成年人名单报表。"""
    report = Report("成年人名单")
    for name in find_adults(users):
        report.add_row(name)
    return report.render()
