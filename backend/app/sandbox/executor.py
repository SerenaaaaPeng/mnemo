"""Python 代码沙箱。

三层防护（从外到内）：
1. 静态检查：AST 白名单，拦截危险模块/函数/dunder/绝对路径
2. 进程隔离：独立子进程 + 独立工作目录 + 清理过的环境变量
3. 运行时约束：超时强杀、输出截断、只收集工作目录内的产物

注意：这不是容器级隔离。本机开发够用，生产环境应该换成 Docker/gVisor。
这些边界要写进 README，面试时也是加分项。
"""

import ast
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from ..config import DATA_DIR
from ..ids import validate_id

WORKSPACE_ROOT = DATA_DIR / "workspace"
WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)

DEFAULT_TIMEOUT = 20  # 秒（numpy/matplotlib 冷启动本身要 1~3 秒）
MAX_OUTPUT = 6000  # 字符

# 允许导入的模块（其余一律拒绝）
ALLOWED_IMPORTS = {
    "math", "statistics", "json", "datetime", "random", "decimal", "fractions",
    "itertools", "functools", "collections", "re", "string",
    "numpy", "pandas", "matplotlib", "sklearn", "scipy",
}

# 禁止直接调用的内置函数
BLOCKED_CALLS = {
    "eval", "exec", "compile", "__import__", "open", "input", "breakpoint",
    "globals", "locals", "vars", "getattr", "setattr", "delattr", "type",
    # 降低字符串拼接绕过路径检查的空间（沙箱仍不是强安全边界）
    "chr", "bytes", "bytearray", "memoryview", "to_bytes",
}

# 禁止出现的名字
BLOCKED_NAMES = {
    "os", "sys", "subprocess", "socket", "shutil", "pathlib", "builtins",
    "importlib", "ctypes", "pickle", "marshal", "inspect", "threading",
    "multiprocessing", "asyncio",
}

# 注入到用户代码前面的可信预置代码：图表后端 + 中文字体
PRELUDE = '''\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
'''


class _Validator(ast.NodeVisitor):
    def __init__(self) -> None:
        self.issues: list[str] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root = alias.name.split(".")[0]
            if root not in ALLOWED_IMPORTS:
                self.issues.append(f"禁止导入模块 `{alias.name}`")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        root = (node.module or "").split(".")[0]
        if root not in ALLOWED_IMPORTS:
            self.issues.append(f"禁止导入模块 `{node.module}`")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in BLOCKED_NAMES:
            self.issues.append(f"禁止使用 `{node.id}`")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id in BLOCKED_CALLS:
            self.issues.append(f"禁止调用 `{func.id}()`")
        if isinstance(func, ast.Attribute) and func.attr in BLOCKED_CALLS:
            self.issues.append(f"禁止调用 `.{func.attr}()`")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr.startswith("__"):
            self.issues.append(f"禁止访问 `{node.attr}`")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        # 拒绝绝对路径和目录穿越，防止读写工作目录之外的文件
        if isinstance(node.value, str):
            value = node.value.strip()
            is_windows_abs = len(value) > 2 and value[1] == ":" and value[2] in "\\/"
            is_unix_abs = value.startswith("/") or value.startswith("\\\\")
            if value.startswith("..") or is_windows_abs or is_unix_abs:
                self.issues.append(f"禁止访问工作目录之外的路径 `{value[:40]}`")
        self.generic_visit(node)


def validate_code(code: str) -> list[str]:
    """返回问题列表，空列表表示通过。"""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"语法错误：第 {exc.lineno} 行 {exc.msg}"]
    validator = _Validator()
    validator.visit(tree)
    # 去重但保持顺序
    return list(dict.fromkeys(validator.issues))


def _safe_env(workspace: Path) -> dict[str, str]:
    """只保留跑 Python 必需的环境变量，不把 API Key 之类的敏感信息带进去。"""
    system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return {
        "SYSTEMROOT": system_root,
        "WINDIR": system_root,
        # Windows 加载 DLL 时会往 %SystemDrive%\ProgramData\... 写 SxS 缓存，
        # 指到工作目录里，避免在真实 C 盘建目录
        "SystemDrive": str(workspace / ".sys"),
        "PATH": str(Path(sys.executable).parent),
        "TEMP": str(workspace / ".tmp"),
        "TMP": str(workspace / ".tmp"),
        "HOME": str(workspace),
        "USERPROFILE": str(workspace),
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(workspace / ".mplconfig"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }


def _truncate(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（输出过长，已截断，共 {len(text)} 字符）"


def run_python(code: str, run_id: str, timeout: int = DEFAULT_TIMEOUT) -> dict:
    """执行一段 Python 代码，返回执行结果和产物文件。"""
    issues = validate_code(code)
    if issues:
        return {
            "ok": False,
            "stdout": "",
            "stderr": "静态检查未通过：\n- " + "\n- ".join(issues),
            "images": [],
            "duration_ms": 0,
        }

    workspace = WORKSPACE_ROOT / run_id
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / ".tmp").mkdir(exist_ok=True)

    script = workspace / "main.py"
    script.write_text(PRELUDE + "\n" + code, encoding="utf-8")

    started = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "main.py"],
            cwd=workspace,
            env=_safe_env(workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        ok = proc.returncode == 0
        stdout, stderr = proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        ok = False
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = f"执行超时（超过 {timeout} 秒），进程已强制终止。"

    duration_ms = int((time.time() - started) * 1000)
    images = sorted(p.name for p in workspace.glob("*.png"))

    return {
        "ok": ok,
        "stdout": _truncate(stdout),
        "stderr": _truncate(stderr),
        "images": images,
        "duration_ms": duration_ms,
    }


def artifact_path(run_id: str, filename: str) -> Path | None:
    """安全地解析产物文件路径，防止 ../ 穿越。"""
    workspace = (WORKSPACE_ROOT / run_id).resolve()
    target = (workspace / filename).resolve()
    if workspace not in target.parents or not target.is_file():
        return None
    return target


def workspace_dir(run_id: str) -> Path:
    validate_id(run_id, "run_id")
    path = WORKSPACE_ROOT / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def resolve_workspace_path(run_id: str, relative: str) -> Path:
    """把相对路径解析到当前 run 的工作区内；越界一律拒绝。"""
    relative = (relative or "").strip()
    if not relative:
        raise ValueError("路径不能为空")
    if relative.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", relative):
        raise ValueError("只允许工作区内的相对路径")
    workspace = workspace_dir(run_id)
    target = (workspace / relative).resolve()
    if target != workspace and workspace not in target.parents:
        raise ValueError("路径越出工作区")
    return target


def list_workspace(run_id: str, max_items: int = 50) -> list[dict]:
    workspace = workspace_dir(run_id)
    items: list[dict] = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(workspace)
        if any(part.startswith(".") for part in rel.parts):
            continue
        items.append({"path": rel.as_posix(), "bytes": path.stat().st_size})
        if len(items) >= max_items:
            break
    return items


def read_workspace_file(run_id: str, relative: str, max_chars: int = 6000) -> dict:
    path = resolve_workspace_path(run_id, relative)
    if not path.is_file():
        raise ValueError(f"文件不存在：{relative}")
    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        "path": relative,
        "chars": len(text),
        "truncated": len(text) > max_chars,
        "content": text[:max_chars],
    }


def save_workspace_bytes(run_id: str, filename: str, data: bytes) -> dict:
    """把用户附件写入工作区。只保留文件名，拒绝路径与非法字符。"""
    safe = Path(filename or "").name.strip()
    if not safe or not re.fullmatch(r"[\w.\- ]{1,120}", safe, flags=re.UNICODE):
        raise ValueError("文件名不合法")
    path = resolve_workspace_path(run_id, safe)
    path.write_bytes(data)
    return {"path": safe, "bytes": len(data)}


def write_workspace_file(run_id: str, relative: str, content: str) -> dict:
    path = resolve_workspace_path(run_id, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"path": relative, "bytes": path.stat().st_size}


def edit_workspace_file(run_id: str, relative: str, old: str, new: str) -> dict:
    path = resolve_workspace_path(run_id, relative)
    if not path.is_file():
        raise ValueError(f"文件不存在：{relative}")
    text = path.read_text(encoding="utf-8")
    occurrences = text.count(old)
    if occurrences != 1:
        raise ValueError(f"待替换内容出现 {occurrences} 次，必须恰好 1 次")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return {"path": relative, "bytes": path.stat().st_size}


def inspect_workspace_data(run_id: str, relative: str) -> dict:
    """探查 CSV：形状、列类型、缺失值、前几行。"""
    path = resolve_workspace_path(run_id, relative)
    if not path.is_file():
        raise ValueError(f"文件不存在：{relative}")

    import pandas as pd

    frame = pd.read_csv(path)
    missing = frame.isna().sum()
    return {
        "path": relative,
        "shape": list(frame.shape),
        "columns": list(frame.columns),
        "dtypes": {col: str(dtype) for col, dtype in frame.dtypes.items()},
        "missing": {col: int(n) for col, n in missing.items() if n},
        "head": frame.head(3).to_dict(orient="records"),
    }
