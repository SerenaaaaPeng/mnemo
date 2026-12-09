"""向量化：本地 sentence-transformers + BGE 中文小模型（CPU 可跑）。

模型首次使用时才加载（约 2~5 秒），避免拖慢服务启动。
"""

import os
import threading

import numpy as np

MODEL_NAME = os.getenv("EMBED_MODEL", "BAAI/bge-small-zh-v1.5")

# 不同模型对前缀的要求不同，混用会显著掉点：
# - BGE 中文：query 加中文指令，文档侧不加
# - E5 系列：query / passage 都要加固定前缀
BGE_ZH_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


def _prefixes() -> tuple[str, str]:
    name = MODEL_NAME.lower()
    if "e5" in name:
        return "query: ", "passage: "
    if "bge" in name and "zh" in name:
        return BGE_ZH_QUERY_PREFIX, ""
    return "", ""

_model = None
_model_lock = threading.Lock()


def _get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer

                _model = SentenceTransformer(MODEL_NAME, device="cpu")
    return _model


def embed_texts(texts: list[str]) -> np.ndarray:
    """文档片段向量，已做 L2 归一化，点积即余弦相似度。"""
    if not texts:
        return np.zeros((0, 0), dtype=np.float32)
    _, passage_prefix = _prefixes()
    prepared = [passage_prefix + text for text in texts]
    vectors = _get_model().encode(
        prepared,
        batch_size=16,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return vectors.astype(np.float32)


def embed_query(query: str) -> np.ndarray:
    query_prefix, _ = _prefixes()
    vector = _get_model().encode(
        [query_prefix + query],
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return vector.astype(np.float32)
