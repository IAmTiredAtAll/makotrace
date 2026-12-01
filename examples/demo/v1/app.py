"""示例项目 V1：用于演示 makoTrace 的函数级 Diff。"""

APP_NAME = "demo"


def load_config(path, defaults=None):
    """读取配置文件并合并默认值。"""
    config = dict(defaults or {})
    if not path:
        return config
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            key, _, value = line.partition("=")
            config[key.strip()] = value.strip()
    return config


def validate_user(name, age, allow_guest=False):
    # 检查用户名与年龄
    if not name:
        return False
    if age < 0:
        raise ValueError("age < 0")
    if allow_guest and name == "guest":
        return True
    return len(name) >= 2


def _parse_int(text):
    """把文本解析成 int，失败返回 0。"""
    try:
        return int(text)
    except ValueError:
        return 0


class UserService:
    """演示用类。"""

    def __init__(self, config):
        self.config = config
        self.users = {}

    def add_user(self, name, age):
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
