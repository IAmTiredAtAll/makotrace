"""示例项目 V2：在 V1 基础上做了一组受控修改，用于演示函数级 Diff。

与 V1 的差异（预期结果）：
- load_config                       仅注释/docstring 变化 —— 应判定「未变化」
- validate_user                     新增归一化逻辑 —— 应判定「修改」
- _parse_int                        已删除 —— 应判定「删除」
- fetch_all                         新函数 —— 应判定「新增」
- UserService.add_user -> register_user  重命名 —— 按删旧增新处理
- UserService.__init__ / find_adults 未动 —— 应判定「未变化」
"""

APP_NAME = "demo"


def load_config(path, defaults=None):
    # 读取配置文件并合并默认值（本函数只改了注释和 docstring，结构指纹不应变化）
    config = dict(defaults or {})
    if not path:
        return config
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            key, _, value = line.partition("=")
            config[key.strip()] = value.strip()
    return config


def validate_user(name, age, allow_guest=False):
    name = name.strip().lower()
    if not name:
        return False
    if age < 0:
        raise ValueError("age < 0")
    if allow_guest and name == "guest":
        return True
    return len(name) >= 2


def fetch_all(users, min_age=0):
    matched = []
    for name, age in users.items():
        if age >= min_age:
            matched.append((name, age))
    return matched


class UserService:
    """演示用类。"""

    def __init__(self, config):
        self.config = config
        self.users = {}

    def register_user(self, name, age):
        if name in self.users:
            return False
        self.users[name] = age
        return True

    def find_adults(self, min_age=18):
        result = []
        for name, age in self.users.items():
            if age >= min_age:
                result.append(name)
        return result
