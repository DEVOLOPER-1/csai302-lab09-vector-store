"""Exact k-NN against HNSW on synthetic vectors.

The comparison uses distance computations, not seconds: this HNSW is a Python loop and
NumPy does the exact scan in one matrix product, so the clock mostly measures the language.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from src.index import HNSWIndex, exact_knn

CONFIG = {"vectors": 2000, "dim": 64, "queries": 20, "k": 10, "ef_values": [10, 50], "seed": 42}


def unit_vectors(count: int, dim: int, rng) -> np.ndarray:
    data = rng.normal(size=(count, dim)).astype(np.float32)
    return data / np.linalg.norm(data, axis=1, keepdims=True)


def run(config=CONFIG) -> dict:
    rng = np.random.default_rng(config["seed"])
    data = unit_vectors(config["vectors"], config["dim"], rng)
    queries = unit_vectors(config["queries"], config["dim"], rng)

    truth = [set(exact_knn(data, query, config["k"])[0].tolist()) for query in queries]

    started = time.perf_counter()
    for query in queries:
        exact_knn(data, query, config["k"])
    exact_ms = (time.perf_counter() - started) / len(queries) * 1000

    index = HNSWIndex(m=16, ef_construction=100, seed=config["seed"]).build(data)
    rows = [{"method": "exact", "ef": None, "recall": 1.0,
             "distances_per_query": len(data), "ms_per_query": exact_ms}]
    for ef in config["ef_values"]:
        recalls, distances = [], 0
        started = time.perf_counter()
        for query, expected in zip(queries, truth):
            index.distance_count = 0
            found = index.search(query, config["k"], ef)
            distances += index.distance_count
            recalls.append(len(set(found.tolist()) & expected) / config["k"])
        ms = (time.perf_counter() - started) / len(queries) * 1000
        rows.append({"method": "hnsw", "ef": ef, "recall": float(np.mean(recalls)),
                     "distances_per_query": distances / len(queries), "ms_per_query": ms})
    return {"config": config, "rows": rows}


def main() -> None:
    result = run()
    print(f"Exact k-NN against HNSW: {result['config']['vectors']} vectors, "
          f"dim {result['config']['dim']}, {result['config']['queries']} queries, "
          f"k={result['config']['k']}, seed {result['config']['seed']}")
    print(f"\n{'method':<8}{'ef':>5}{'recall@10':>12}{'distances/query':>17}{'ms/query':>11}")
    for row in result["rows"]:
        ef = "-" if row["ef"] is None else str(row["ef"])
        print(f"{row['method']:<8}{ef:>5}{row['recall']:>12.3f}"
              f"{row['distances_per_query']:>17.0f}{row['ms_per_query']:>11.2f}")
    Path("results").mkdir(exist_ok=True)
    Path("results/benchmark.json").write_text(json.dumps(result, indent=2) + "\n")
    print("\nsaved results/benchmark.json")


if __name__ == "__main__":
    main()
