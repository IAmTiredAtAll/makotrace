"""Longest-call-axis fixture: a shortcut, a cycle, and an unknown branch."""


def start(value):
    result = read(value)
    store(result)  # Shortcut must not shorten the longest call chain.
    unknown_sink(result)
    return result


def read(value):
    return normalize(value)


def normalize(value):
    return store(value)


def store(value):
    return notify(value)


def notify(value):
    return value


def cycle_a(value):
    return cycle_b(value)


def cycle_b(value):
    if value:
        cycle_a(value - 1)
    return notify(value)
