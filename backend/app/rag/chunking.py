"""文本切分：按句子边界打包，保留重叠，避免把一句话拦腰截断。"""

import re

_SENTENCE_END = re.compile(r"(?<=[。！？!?；;\n])")


def split_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)

    sentences: list[str] = []
    for paragraph in text.split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        sentences.extend(s.strip() for s in _SENTENCE_END.split(paragraph) if s.strip())

    chunks: list[str] = []
    current: list[str] = []
    length = 0

    for sentence in sentences:
        if length + len(sentence) > chunk_size and current:
            chunks.append("".join(current))
            # 保留末尾若干句作为重叠，保证跨块语义连续
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(current):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev)
            current = tail
            length = tail_len
        current.append(sentence)
        length += len(sentence)

    if current:
        chunks.append("".join(current))

    return [c.strip() for c in chunks if c.strip()]
