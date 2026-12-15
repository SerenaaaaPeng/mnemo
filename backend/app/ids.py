"""用户 / 任务 ID 的格式校验。

所有来自请求头、路径参数、事件文件的 ID 都会拼进文件路径，
必须限制字符集，防止 ../ 或盘符穿越出 data/ 目录。
"""

import re

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def is_valid_id(value: str) -> bool:
    return isinstance(value, str) and bool(_ID_PATTERN.fullmatch(value))


def validate_id(value: str, kind: str = "id") -> str:
    if not is_valid_id(value):
        raise ValueError(f"非法的 {kind}: {value!r}")
    return value
