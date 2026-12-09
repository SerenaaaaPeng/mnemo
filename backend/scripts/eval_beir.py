"""通用 BEIR 检索评测。

支持任意 BEIR 格式数据集（corpus.jsonl / queries.jsonl / qrels/test.tsv）。
默认用 NFCorpus：3633 篇生物医学摘要，323 条测试查询。

指标：Recall@K / Hit@K / MRR@10 / P95 延迟，并对比纯向量、纯 BM25、混合三路。

用法：
    .venv/Scripts/python -m scripts.eval_beir
    .venv/Scripts/python -m scripts.eval_beir --dataset data/benchmarks/nfcorpus --top-k 5
    .venv/Scripts/python -m scripts.eval_beir --max-docs 500 --max-queries 50 --rebuild
"""

import argparse
import json
import shutil
import time
from pathlib import Path

from app.rag.store import KB_ROOT, KBIndex

DATA_DIR = Path(__file__).resolve().parent.parent / "data/benchmarks"
DEFAULT_DATASET = DATA_DIR / "nfcorpus"


def load_corpus(dataset: Path, max_docs: int | None) -> dict[str, str]:
    docs: dict[str, str] = {}
    with (dataset / "corpus.jsonl").open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            docs[row["_id"]] = f"{row.get('title', '')} {row['text']}".strip()
            if max_docs and len(docs) >= max_docs:
                break
    return docs


def load_queries(dataset: Path) -> dict[str, str]:
    queries: dict[str, str] = {}
    with (dataset / "queries.jsonl").open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            queries[row["_id"]] = row["text"]
    return queries


def load_qrels(dataset: Path, split: str = "test") -> dict[str, set[str]]:
    qrels: dict[str, set[str]] = {}
    path = dataset / "qrels" / f"{split}.tsv"
    with path.open(encoding="utf-8") as f:
        next(f)  # header
        for line in f:
            parts = line.strip().split("\t")
            if len(parts) < 3:
                continue
            qid, doc_id, score = parts[0], parts[1], parts[2]
            if int(score) > 0:
                qrels.setdefault(qid, set()).add(doc_id)
    return qrels


def build_index(dataset_name: str, corpus: dict[str, str], rebuild: bool) -> KBIndex:
    user = f"__eval_{dataset_name}__"
    if rebuild:
        shutil.rmtree(KB_ROOT / user, ignore_errors=True)

    index = KBIndex(user)
    if len(index.chunks) == len(corpus):
        print(f"复用已有索引：{len(index.chunks)} 篇")
        return index

    if index.chunks:
        shutil.rmtree(KB_ROOT / user, ignore_errors=True)
        index = KBIndex(user)

    print(f"建立索引：{len(corpus)} 篇，首次向量化约 1~3 分钟…")
    started = time.time()
    index.add_documents(list(corpus.items()))
    print(f"索引完成，用时 {time.time() - started:.1f}s")
    return index


def evaluate(
    index: KBIndex,
    queries: dict[str, str],
    qrels: dict[str, set[str]],
    mode: str,
    top_k: int,
    max_queries: int | None,
    alpha: float = 0.5,
) -> dict:
    query_ids = [qid for qid in qrels if qid in queries]
    if max_queries:
        query_ids = query_ids[:max_queries]

    recall_sum = 0.0
    hit = 0
    mrr_sum = 0.0
    latencies: list[float] = []

    for qid in query_ids:
        started = time.perf_counter()
        results = index.search(queries[qid], top_k=top_k, mode=mode, alpha=alpha)
        latencies.append((time.perf_counter() - started) * 1000)

        retrieved = [r["doc"] for r in results]
        relevant = qrels[qid]
        found = [doc for doc in retrieved if doc in relevant]

        recall_sum += len(found) / len(relevant)
        hit += int(bool(found))
        if found:
            mrr_sum += 1.0 / (retrieved.index(found[0]) + 1)

    n = len(query_ids)
    latencies.sort()
    p95 = latencies[max(0, int(len(latencies) * 0.95) - 1)] if latencies else 0.0

    return {
        "mode": mode,
        "queries": n,
        f"recall@{top_k}": round(recall_sum / n, 4),
        f"hit@{top_k}": round(hit / n, 4),
        "mrr@10": round(mrr_sum / n, 4),
        "p95_ms": round(p95, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--split", default="test")
    parser.add_argument("--max-docs", type=int, default=None)
    parser.add_argument("--max-queries", type=int, default=None)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--alpha", type=float, default=0.5, help="hybrid 模式下向量权重")
    parser.add_argument("--rebuild", action="store_true")
    args = parser.parse_args()

    dataset: Path = args.dataset
    name = dataset.name

    corpus = load_corpus(dataset, args.max_docs)
    queries = load_queries(dataset)
    qrels = load_qrels(dataset, args.split)
    print(f"数据集 {name}：语料 {len(corpus)} 篇，查询 {len(qrels)} 条\n")

    index = build_index(name, corpus, args.rebuild)

    rows = []
    for mode in ("vector", "bm25", "hybrid"):
        row = evaluate(
            index, queries, qrels, mode, args.top_k, args.max_queries, args.alpha
        )
        rows.append(row)
        print(
            f"{mode:7s} Recall@{args.top_k}={row[f'recall@{args.top_k}']:.2%}  "
            f"Hit@{args.top_k}={row[f'hit@{args.top_k}']:.2%}  "
            f"MRR={row['mrr@10']:.3f}  P95={row['p95_ms']:.0f}ms"
        )

    out = DATA_DIR / f"{name}_result.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n结果已写入 {out}")


if __name__ == "__main__":
    main()
