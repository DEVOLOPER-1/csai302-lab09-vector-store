"""Command line: one question, or an interactive loop, over the course lab corpus."""

from __future__ import annotations

import argparse
import time
from typing import NamedTuple

import numpy as np

from src.chunking import Chunk, chunk_corpus
from src.embed import HashingEmbedder
from src.index import HNSWIndex
from src.rag import answer_question


class Pipeline(NamedTuple):
    chunks: list[Chunk]
    embedder: HashingEmbedder
    matrix: np.ndarray
    index: HNSWIndex | None


def build_pipeline(docs_dir: str = "data/labs", dim: int = 512, chunk_size: int = 150,
                   overlap: int = 30, method: str = "hnsw", seed: int = 42) -> Pipeline:
    chunks = chunk_corpus(docs_dir, chunk_size, overlap)
    embedder = HashingEmbedder(dim).fit(chunk.text for chunk in chunks)
    matrix = embedder.embed_many([chunk.text for chunk in chunks])
    index = None
    if method == "hnsw":
        index = HNSWIndex(m=16, ef_construction=100, seed=seed).build(matrix)
    return Pipeline(chunks, embedder, matrix, index)


def ask(question: str, pipeline, k: int = 5, method: str = "hnsw", ef: int = 50,
        min_score: float = 0.25, min_overlap: int = 1):
    return answer_question(question, pipeline.embedder, pipeline.chunks, pipeline.matrix, k=k,
                           method=method, index=pipeline.index, ef=ef, min_score=min_score,
                           min_overlap=min_overlap)


def show(answer, diagnostic: bool = False) -> None:
    print(f"Question: {answer.question}")
    print(f"\nAnswer:\n  {answer.text}\n")
    if answer.hits:
        print("Sources:")
        for rank, hit in enumerate(answer.hits, start=1):
            print(f"  {rank}. [{hit.chunk.chunk_id}] cosine={hit.score:.3f} "
                  f"{hit.chunk.source} :: {hit.chunk.heading}")
    print(f"\nDecision: {'answered' if answer.passed else 'abstained'} | {answer.reason}")
    if diagnostic:
        print("\n--- prompt given to a generator ---")
        print(answer.prompt)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="main.py", description=__doc__)
    parser.add_argument("-q", "--question", help="ask one question and exit")
    parser.add_argument("--docs-dir", default="data/labs")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--method", choices=["exact", "hnsw"], default="hnsw")
    parser.add_argument("--ef", type=int, default=50)
    parser.add_argument("--min-score", type=float, default=0.25)
    parser.add_argument("--min-overlap", type=int, default=1)
    parser.add_argument("--diagnostic", action="store_true")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    started = time.perf_counter()
    pipeline = build_pipeline(args.docs_dir, method=args.method)
    print(f"[index] {len(pipeline.chunks)} chunks, dim {pipeline.embedder.dim}, "
          f"method {args.method}, "
          f"built in {time.perf_counter() - started:.2f}s")

    if args.question:
        started = time.perf_counter()
        answer = ask(args.question, pipeline, k=args.k, method=args.method, ef=args.ef,
                     min_score=args.min_score, min_overlap=args.min_overlap)
        show(answer, args.diagnostic)
        print(f"Time: {time.perf_counter() - started:.3f}s")
        return 0

    print("Type a question and press Enter; an empty line or 'exit' quits.")
    while True:
        try:
            question = input("question> ").strip()
        except EOFError:
            break
        if not question or question.lower() in {"exit", "quit"}:
            break
        show(ask(question, pipeline, k=args.k, method=args.method, ef=args.ef,
                 min_score=args.min_score, min_overlap=args.min_overlap))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
