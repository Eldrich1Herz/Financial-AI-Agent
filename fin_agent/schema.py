"""Минимальная проверка аргументов по JSON-схеме (типы, enum, обязательные поля, лишние поля)."""
from __future__ import annotations


def check(schema: dict, value, path: str = "args") -> str | None:
    t = schema.get("type")
    if "enum" in schema and value not in schema["enum"]:
        return f"{path}: значение {value!r} не входит в {schema['enum']}"
    if t == "string":
        if not isinstance(value, str):
            return f"{path}: ожидалась строка"
        if len(value) > schema.get("maxLength", 200):
            return f"{path}: строка слишком длинная"
    elif t == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"{path}: ожидалось целое число"
        if "minimum" in schema and value < schema["minimum"]:
            return f"{path}: меньше {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            return f"{path}: больше {schema['maximum']}"
    elif t == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"{path}: ожидалось число"
    elif t == "array":
        if not isinstance(value, list):
            return f"{path}: ожидался массив"
        if len(value) > schema.get("maxItems", 50):
            return f"{path}: слишком много элементов"
        for i, v in enumerate(value):
            e = check(schema.get("items", {}), v, f"{path}[{i}]")
            if e:
                return e
    elif t == "object":
        if not isinstance(value, dict):
            return f"{path}: ожидался объект"
        props = schema.get("properties", {})
        for r in schema.get("required", []):
            if r not in value:
                return f"{path}: нет обязательного поля {r}"
        for k, v in value.items():
            if k not in props:
                return f"{path}: неизвестное поле {k}"
            e = check(props[k], v, f"{path}.{k}")
            if e:
                return e
    return None
