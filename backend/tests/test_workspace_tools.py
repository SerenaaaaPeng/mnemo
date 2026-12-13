"""工作区文件工具：读写、局部编辑、列举、CSV 探查、越界拦截。"""

import pytest

from app.sandbox.executor import (
    edit_workspace_file,
    inspect_workspace_data,
    list_workspace,
    read_workspace_file,
    resolve_workspace_path,
    workspace_dir,
    write_workspace_file,
)

RUN = "pytest_workspace"


def test_write_read_roundtrip():
    write_workspace_file(RUN, "notes/a.txt", "hello 世界")
    result = read_workspace_file(RUN, "notes/a.txt")
    assert result["content"] == "hello 世界"
    assert result["truncated"] is False


def test_edit_requires_single_match():
    write_workspace_file(RUN, "code.py", "x = 1\ny = 2\n")
    edit_workspace_file(RUN, "code.py", "x = 1", "x = 10")
    assert "x = 10" in read_workspace_file(RUN, "code.py")["content"]

    with pytest.raises(ValueError):
        edit_workspace_file(RUN, "code.py", "nope", "x")


def test_list_files():
    write_workspace_file(RUN, "out/chart.png", "fake")
    names = {item["path"] for item in list_workspace(RUN)}
    assert "out/chart.png" in names


def test_inspect_csv():
    write_workspace_file(RUN, "data.csv", "a,b\n1,\n2,3\n")
    info = inspect_workspace_data(RUN, "data.csv")
    assert info["shape"] == [2, 2]
    assert info["missing"]["b"] == 1


@pytest.mark.parametrize("bad", ["../secret.txt", "/etc/passwd", "C:/Windows/win.ini", "a/../../b"])
def test_traversal_blocked(bad):
    with pytest.raises(ValueError):
        resolve_workspace_path(RUN, bad)


def test_workspace_dir_created():
    assert workspace_dir(RUN).is_dir()
