"""知识库存储与混合检索。

每个用户一个独立索引：
  data/kb/<user_id>/documents.json   文档元数据
  data/kb/<user_id>/chunks.jsonl     片段
  data/kb/<user_id>/vectors.npy      向量（已归一化）

检索 = 向量召回 + BM25 召回 -> RRF 融合排序。
"""

import json
import threading
import time
import uuid
from pathlib import Path

import jieba
import numpy as np
from rank_bm25 import BM25Okapi

from ..config import DATA_DIR
from ..ids import validate_id
from .embedder import MODEL_NAME, embed_query, embed_texts

KB_ROOT = DATA_DIR / "kb"
RRF_K = 60  # RRF 平滑常数
CANDIDATES = 30  # 每路召回数量


def _tokenize(text: str) -> list[str]:
    return [w.strip().lower() for w in jieba.lcut(text) if w.strip()]


class KBIndex:
    def __init__(self, user_id: str):
        validate_id(user_id, "user_id")
        self.user_id = user_id
        self.dir = KB_ROOT / user_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

        self.documents: list[dict] = []
        self.chunks: list[dict] = []
        self.vectors: np.ndarray | None = None
        self.bm25: BM25Okapi | None = None
        self._load()

    # ------------------------------------------------------------ 持久化
    def _meta_file(self) -> Path:
        return self.dir / "meta.json"

    def _save_meta(self) -> None:
        meta: dict = {"model": MODEL_NAME}
        if self.vectors is not None and self.vectors.ndim == 2:
            meta["dim"] = int(self.vectors.shape[1])
        self._meta_file().write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

    def _load(self) -> None:
        docs_file = self.dir / "documents.json"
        if docs_file.exists():
            self.documents = json.loads(docs_file.read_text(encoding="utf-8"))

        chunks_file = self.dir / "chunks.jsonl"
        if chunks_file.exists():
            with chunks_file.open(encoding="utf-8") as f:
                self.chunks = [json.loads(line) for line in f if line.strip()]

        meta: dict = {}
        if self._meta_file().exists():
            meta = json.loads(self._meta_file().read_text(encoding="utf-8"))

        vectors_file = self.dir / "vectors.npy"
        # 必须 meta 里记录的模型与当前模型一致；老索引缺少 meta 时宁可按当前模型重建，
        # 否则切换模型后会把旧维度向量读进来，查询时矩阵乘法直接报错
        same_model = meta.get("model") == MODEL_NAME
        if vectors_file.exists() and self.chunks and same_model:
            saved = np.load(vectors_file)
            expected_dim = meta.get("dim")
            dim_ok = expected_dim is None or (saved.ndim == 2 and saved.shape[1] == expected_dim)
            # 行数或维度对不上说明索引状态不一致，宁可重建
            if saved.ndim == 2 and len(saved) == len(self.chunks) and dim_ok:
                self.vectors = saved

        if self.chunks and self.vectors is None:
            # 换模型、缺 meta、丢文件、行列数不一致：全部重新向量化
            self.vectors = embed_texts([c["text"] for c in self.chunks])
            np.save(vectors_file, self.vectors)
            self._save_meta()

        if not self.chunks and not self._meta_file().exists():
            self._save_meta()

        self._rebuild_bm25()

    def _rebuild_bm25(self) -> None:
        if not self.chunks:
            self.bm25 = None
            return
        corpus = [_tokenize(c["text"]) for c in self.chunks]
        self.bm25 = BM25Okapi(corpus)

    def _save(self) -> None:
        (self.dir / "documents.json").write_text(
            json.dumps(self.documents, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        with (self.dir / "chunks.jsonl").open("w", encoding="utf-8") as f:
            for chunk in self.chunks:
                f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
        if self.vectors is not None:
            np.save(self.dir / "vectors.npy", self.vectors)
        self._save_meta()

    # ------------------------------------------------------------ 写入
    def add_document(self, name: str, texts: list[str]) -> dict:
        doc_id = uuid.uuid4().hex[:10]
        with self.lock:
            start = len(self.chunks)
            for i, text in enumerate(texts):
                self.chunks.append(
                    {
                        "id": f"{doc_id}:{i}",
                        "doc_id": doc_id,
                        "doc_name": name,
                        "index": i,
                        "text": text,
                    }
                )
            new_vectors = embed_texts(texts)
            if self.vectors is None or self.vectors.size == 0:
                self.vectors = new_vectors
            else:
                self.vectors = np.vstack([self.vectors, new_vectors])

            doc = {
                "id": doc_id,
                "name": name,
                "chunks": len(texts),
                "created_at": int(time.time()),
            }
            self.documents.append(doc)
            self._rebuild_bm25()
            self._save()
        return doc

    def add_documents(self, items: list[tuple[str, str]]) -> list[dict]:
        """批量入库：items = [(name, text)]，只做一次向量化和落盘。

        用于大规模语料（例如公开评测集），逐篇调用 add_document 会重复重建
        BM25 和重写向量文件，5000 篇能慢上几分钟。
        """
        with self.lock:
            new_chunks: list[dict] = []
            new_docs: list[dict] = []
            now = int(time.time())
            for name, text in items:
                doc_id = uuid.uuid4().hex[:10]
                new_docs.append(
                    {"id": doc_id, "name": name, "chunks": 1, "created_at": now}
                )
                new_chunks.append(
                    {
                        "id": f"{doc_id}:0",
                        "doc_id": doc_id,
                        "doc_name": name,
                        "index": 0,
                        "text": text,
                    }
                )

            self.documents.extend(new_docs)
            self.chunks.extend(new_chunks)
            vectors = embed_texts([c["text"] for c in new_chunks])
            if self.vectors is None or self.vectors.size == 0:
                self.vectors = vectors
            else:
                self.vectors = np.vstack([self.vectors, vectors])

            self._rebuild_bm25()
            self._save()
            return new_docs

    def delete_document(self, doc_id: str) -> bool:
        with self.lock:
            if not any(d["id"] == doc_id for d in self.documents):
                return False
            keep = [i for i, c in enumerate(self.chunks) if c["doc_id"] != doc_id]
            self.chunks = [self.chunks[i] for i in keep]
            if self.vectors is not None and len(keep):
                self.vectors = self.vectors[keep]
            elif not keep:
                self.vectors = None
            self.documents = [d for d in self.documents if d["id"] != doc_id]
            self._rebuild_bm25()
            self._save()
            return True

    # ------------------------------------------------------------ 检索
    def search(
        self,
        query: str,
        top_k: int = 5,
        mode: str = "hybrid",
        alpha: float = 0.5,
    ) -> list[dict]:
        """mode: hybrid（默认）/ vector / bm25，方便做对比评测。

        hybrid 模式下 alpha 是向量一路的权重（0~1），其余给 BM25。
        默认 0.5 是等权；不同语料上最优值不同，可用 dev 集调。
        """
        with self.lock:
            if not self.chunks or self.vectors is None or self.bm25 is None:
                return []

            query_vector = embed_query(query)[0]
            vector_scores = self.vectors @ query_vector
            bm25_scores = np.asarray(self.bm25.get_scores(_tokenize(query)))

            if mode == "vector":
                order = np.argsort(-vector_scores)[:top_k]
                ranked = [(int(i), float(vector_scores[i])) for i in order]
            elif mode == "bm25":
                order = np.argsort(-bm25_scores)[:top_k]
                ranked = [(int(i), float(bm25_scores[i])) for i in order]
            else:
                vector_rank = np.argsort(-vector_scores)[:CANDIDATES]
                bm25_rank = np.argsort(-bm25_scores)[:CANDIDATES]

                # Reciprocal Rank Fusion：只看名次，不看两路分数量纲。
                # alpha 控制向量一路的权重，1-alpha 给 BM25。
                w_vector = max(0.0, min(1.0, alpha))
                w_bm25 = 1.0 - w_vector
                fused: dict[int, float] = {}
                for rank, idx in enumerate(vector_rank):
                    fused[int(idx)] = fused.get(int(idx), 0.0) + w_vector / (RRF_K + rank + 1)
                for rank, idx in enumerate(bm25_rank):
                    fused[int(idx)] = fused.get(int(idx), 0.0) + w_bm25 / (RRF_K + rank + 1)
                ranked = sorted(fused.items(), key=lambda kv: kv[1], reverse=True)[:top_k]

            results = []
            for idx, score in ranked:
                chunk = self.chunks[idx]
                results.append(
                    {
                        "id": chunk["id"],
                        "doc": chunk["doc_name"],
                        "chunk": chunk["index"],
                        "text": chunk["text"],
                        "score": round(float(score), 5),
                        "vector_score": round(float(vector_scores[idx]), 4),
                        "bm25_score": round(float(bm25_scores[idx]), 4),
                    }
                )
            return results

    def stats(self) -> dict:
        return {
            "documents": len(self.documents),
            "chunks": len(self.chunks),
        }


# 进程内按用户缓存索引，避免每次请求都读盘
_indexes: dict[str, KBIndex] = {}
_indexes_lock = threading.Lock()
MAX_CACHED_INDEXES = 256


def get_index(user_id: str) -> KBIndex:
    with _indexes_lock:
        if user_id not in _indexes:
            if len(_indexes) >= MAX_CACHED_INDEXES:
                _indexes.pop(next(iter(_indexes)))
            _indexes[user_id] = KBIndex(user_id)
        return _indexes[user_id]
