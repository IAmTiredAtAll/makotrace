"""Natural-language overview example: graph this file with --overview 10."""
from pathlib import Path


# mako: 生成成年人名单报告
def create_report(path, output=None):
    users = read_users(path)
    adults = select_adults(users)
    report = render_report(adults)
    if output:
        save_report(output, report)
    return report


# mako: 读取用户资料
def read_users(path):
    return parse_users(read_text(path))


# mako: 从文件读取文本
def read_text(path):
    return Path(path).read_text(encoding="utf-8")


# mako: 将每行资料整理为用户记录
def parse_users(text):
    result = []
    for line in text.splitlines():
        if line.strip():
            result.append(parse_user(line))
    return result


# mako: 提取姓名与年龄
def parse_user(line):
    name, age = line.split(",", 1)
    return {"name": clean_name(name), "age": parse_age(age)}


# mako: 清理姓名中的多余空格
def clean_name(name):
    return name.strip()


# mako: 将年龄转换为数字
def parse_age(age):
    return int(age.strip())


# mako: 筛选年满十八岁的用户
def select_adults(users):
    return [user for user in users if is_adult(user)]


# mako: 检查用户是否年满十八岁
def is_adult(user):
    return user["age"] >= 18


# mako: 组织名单标题与每行内容
def render_report(users):
    lines = ["成年人名单"]
    for user in users:
        lines.append(format_row(user))
    return "\n".join(lines)


# mako: 整理一位用户的展示内容
def format_row(user):
    return "- " + user["name"]


# mako: 将报告保存到文件
def save_report(path, report):
    Path(path).write_text(report, encoding="utf-8")
