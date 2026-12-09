"""切分测试：长度控制、重叠、空输入。"""

from app.rag.chunking import split_text


def test_empty_text():
    assert split_text("   \n\n  ") == []


def test_respects_chunk_size():
    text = "这是一个句子。" * 100
    chunks = split_text(text, chunk_size=100, overlap=20)
    assert all(len(c) <= 130 for c in chunks)  # 允许一个句子的溢出
    assert len(chunks) > 1


def test_overlap_between_chunks():
    text = "".join(f"第{i}句话的内容。 " for i in range(50))
    chunks = split_text(text, chunk_size=80, overlap=30)
    assert len(chunks) >= 2
    # 前一块的结尾应当出现在后一块的开头附近
    tail = chunks[0][-10:]
    assert tail in chunks[1]


def test_sentence_boundary_preferred():
    text = "短句一。短句二。短句三。短句四。"
    chunks = split_text(text, chunk_size=12, overlap=0)
    # 不应该在句子中间截断
    for chunk in chunks:
        assert chunk.endswith("。")
