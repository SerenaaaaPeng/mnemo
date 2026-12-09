"""在 dev 集上调混合检索的融合权重，再在 test 集上汇报。

避免在 test 上调参（那属于数据泄漏）：
  1. dev 集网格搜索 alpha（向量权重）
  2. 用最优 alpha 在 test 集跑一次，作为最终指标

用法：
    .venv/Scripts/python -m scripts.tune_fusion
"""

import json
import time
from pathlib import Path

from app.rag.store import KB_ROOT, KBIndex
from scripts.eval_beir import DATA_DIR, load_corpus, load_qrels, load_queries

DATASET_NAME = "nfcorpus"
ALPHAS = [0.0, 0.15, 0.3, 0.45, 0.6, 0.75, 1.0]
TOP_K = 5


def metrics(index: KBIndex, queries, qrels, alpha: float) -> dict:
    hit = 0
    mrr = 0.0
    latencies: list[float] = []

    for qid, relevant in qrels.items():
        started = time.perf_counter()
        results = index.search(queries[qid], top_k=TOP_K, mode="hybrid", alpha=alpha)
        latencies.append((time.perf_counter() - started) * 1000)

        retrieved = [r["doc"] for r in results]
        found = [d for d in retrieved if d in relevant]
        if found:
            hit += 1
            mrr += 1.0 / (retrieved.index(found[0]) + 1)

    n = len(qrels)
    latencies.sort()
    return {
        "alpha": alpha,
        "hit@5": hit / n,
        "mrr@10": mrr / n,
        "p95_ms": latencies[max(0, int(len(latencies) * 0.95) - 1)],
    }


def main() -> None:
    dataset = DATA_DIR / DATASET_NAME
    queries = load_queries(dataset)
    dev = {qid: docs for qid, docs in load_qrels(dataset, "dev").items() if qid in queries}
    test = {qid: docs for qid, docs in load_qrels(dataset, "test").items() if qid in queries}
    print(f"dev {len(dev)} 条，test {len(test)} 条")

    index = KBIndex(f"__eval_{DATASET_NAME}__")
    if not index.chunks:
        corpus = load_corpus(dataset, None)
        print(f"建立索引 {len(corpus)} 篇…")
        index.add_documents(list(corpus.items()))

    print("\n在 dev 上调 alpha（向量权重）：")
    dev_rows = []
    for alpha in ALPHAS:
        row = metrics(index, queries, dev, alpha)
        dev_rows.append(row)
        print(f"  alpha={alpha:.2f}  Hit@5={row['hit@5']:.2%}  MRR={row['mrr@10']:.3f}")

    best = max(dev_rows, key=lambda r: (r["hit@5"], r["mrr@10"]))
    print(f"\n最优 alpha={best['alpha']:.2f}（dev Hit@5={best['hit@5']:.2%}）")

    test_row = metrics(index, queries, test, best["alpha"])
    print(
        f"test 结果：Hit@5={test_row['hit@5']:.2%}  MRR={test_row['mrr@10']:.3f}  "
        f"P95={test_row['p95_ms']:.0f}ms"
    )

    out = DATA_DIR / f"{DATASET_NAME}_tuning.json"
    out.write_text(
        json.dumps(
            {"dev": dev_rows, "best_alpha": best["alpha"], "test": test_row},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"结果已写入 {out}")


if __name__ == "__main__":
    main()
