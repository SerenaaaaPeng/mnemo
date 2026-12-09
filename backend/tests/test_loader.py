"""文档解析测试：文本 / Markdown / 不支持类型 / 空文档。"""

import pytest

from app.rag.loader import load_document


def test_load_markdown():
    text = load_document("说明.md", "# 标题\n\n正文内容。".encode("utf-8"))
    assert "正文内容" in text


def test_load_txt_with_bom_and_gbk():
    # UTF-8 解不开的字节不应当让整个上传失败
    text = load_document("旧文件.txt", b"hello \xff\xfe world")
    assert "hello" in text


def test_reject_unsupported_type():
    with pytest.raises(ValueError):
        load_document("data.docx", b"whatever")


def test_reject_empty_document():
    with pytest.raises(ValueError):
        load_document("empty.txt", b"   \n  ")
