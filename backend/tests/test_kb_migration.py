"""知识库索引模型迁移：缺 meta 或换模型时必须重建，不能混用不同维度向量。"""

import json

import numpy as np

import app.rag.store as store_module
from app.rag.store import KBIndex


def _write_legacy_index(root, user_id, dim):
    directory = root / user_id
    directory.mkdir(parents=True, exist_ok=True)
    chunk = {"id": "d:0", "doc_id": "d", "doc_name": "n", "index": 0, "text": "hello"}
    (directory / "chunks.jsonl").write_text(
        json.dumps(chunk, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    np.save(directory / "vectors.npy", np.ones((1, dim), dtype=np.float32))
    return directory


def test_legacy_index_without_meta_is_rebuilt(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "KB_ROOT", tmp_path)
    monkeypatch.setattr(store_module, "MODEL_NAME", "model-A")

    def fake_embed(texts):
        return np.ones((len(texts), 4), dtype=np.float32)

    monkeypatch.setattr(store_module, "embed_texts", fake_embed)
    directory = _write_legacy_index(tmp_path, "u1", dim=8)  # 老索引，8 维且无 meta

    index = KBIndex("u1")
    assert index.vectors.shape == (1, 4)
    meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    assert meta == {"model": "model-A", "dim": 4}


def test_model_switch_rebuilds_with_new_dimension(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "KB_ROOT", tmp_path)
    monkeypatch.setattr(store_module, "MODEL_NAME", "model-A")
    monkeypatch.setattr(
        store_module, "embed_texts", lambda texts: np.ones((len(texts), 4), dtype=np.float32)
    )
    _write_legacy_index(tmp_path, "u2", dim=4)
    first = KBIndex("u2")
    assert first.vectors.shape == (1, 4)

    monkeypatch.setattr(store_module, "MODEL_NAME", "model-B")
    monkeypatch.setattr(
        store_module, "embed_texts", lambda texts: np.ones((len(texts), 3), dtype=np.float32)
    )
    second = KBIndex("u2")
    assert second.vectors.shape == (1, 3)
    meta = json.loads((tmp_path / "u2" / "meta.json").read_text(encoding="utf-8"))
    assert meta == {"model": "model-B", "dim": 3}
