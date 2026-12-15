"""沙箱安全测试：每个用例对应一种逃逸/滥用方式。"""

from app.sandbox.executor import artifact_path, run_python, validate_code


def test_normal_execution():
    result = run_python("print(2 ** 10)", run_id="pytest_normal")
    assert result["ok"] is True
    assert "1024" in result["stdout"]


def test_plot_produces_artifact():
    code = (
        "import matplotlib.pyplot as plt\n"
        "plt.plot([1, 2, 3], [1, 4, 9])\n"
        "plt.savefig('chart.png')\n"
    )
    result = run_python(code, run_id="pytest_plot")
    assert result["ok"] is True
    assert "chart.png" in result["images"]
    assert artifact_path("pytest_plot", "chart.png") is not None


def test_blocks_dangerous_import():
    issues = validate_code("import os\nos.system('whoami')")
    assert any("os" in issue for issue in issues)


def test_blocks_file_access():
    issues = validate_code("open('C:/Windows/win.ini').read()")
    assert any("open" in issue for issue in issues)


def test_blocks_dunder_access():
    issues = validate_code("print((1).__class__)")
    assert any("__class__" in issue for issue in issues)


def test_blocks_absolute_path():
    issues = validate_code("x = '/etc/passwd'")
    assert any("工作目录" in issue for issue in issues)


def test_syntax_error_reported():
    issues = validate_code("print('hello'")
    assert any("语法错误" in issue for issue in issues)


def test_timeout_kills_process():
    result = run_python("while True:\n    pass", run_id="pytest_timeout", timeout=2)
    assert result["ok"] is False
    assert "超时" in result["stderr"]


def test_artifact_path_traversal_rejected():
    assert artifact_path("pytest_normal", "../../../.env") is None
    assert artifact_path("pytest_normal", "..\\..\\.env") is None


def test_blocks_chr_bypass():
    issues = validate_code("import pandas as pd\npd.read_csv('C' + chr(92) + 'x')")
    assert any("chr" in issue for issue in issues)
