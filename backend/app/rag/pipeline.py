"""知识库高层接口：入库、列出、删除、检索。"""

from .chunking import split_text
from .loader import load_document
from .store import get_index

MAX_FILE_BYTES = 20 * 1024 * 1024  # 20 MB


def ingest_document(user_id: str, filename: str, data: bytes) -> dict:
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("文件超过 20 MB 限制")

    text = load_document(filename, data)
    chunks = split_text(text)
    if not chunks:
        raise ValueError("文档切分后没有内容")

    index = get_index(user_id)
    doc = index.add_document(filename, chunks)
    return {**doc, "chars": len(text)}


def list_documents(user_id: str) -> list[dict]:
    return get_index(user_id).documents


def delete_document(user_id: str, doc_id: str) -> bool:
    return get_index(user_id).delete_document(doc_id)


def search(
    user_id: str,
    query: str,
    top_k: int = 5,
    mode: str = "hybrid",
    alpha: float = 0.5,
) -> list[dict]:
    return get_index(user_id).search(query, top_k=top_k, mode=mode, alpha=alpha)


def stats(user_id: str) -> dict:
    return get_index(user_id).stats()
