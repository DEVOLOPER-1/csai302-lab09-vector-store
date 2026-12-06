"""Exact k-NN and a HNSW index over unit vectors, both in plain NumPy and Python.

The HNSW graph has one node per vector. Upper layers hold exponentially fewer nodes and act
as express lanes; layer 0 is the full graph and carries the best-first search that returns
the answer. Every similarity computation is counted, because that count is the cost measure
the benchmark compares.
"""

from __future__ import annotations

import heapq
import math

import numpy as np


def exact_knn(matrix: np.ndarray, query: np.ndarray, k: int):
    """Top k rows by cosine similarity, ties broken by row index. Returns (ids, scores)."""
    if len(matrix) == 0:
        return np.empty(0, dtype=int), np.empty(0, dtype=np.float32)
    scores = matrix @ np.asarray(query, dtype=np.float32)
    k = min(k, len(scores))
    order = np.lexsort((np.arange(len(scores)), -scores))[:k]
    return order, scores[order]


class HNSWIndex:
    def __init__(self, m: int = 16, ef_construction: int = 100, seed: int = 42):
        if m < 2:
            raise ValueError("m must be at least 2")
        self.m = m
        self.m0 = 2 * m
        self.ef_construction = ef_construction
        self.rng = np.random.default_rng(seed)
        self.level_scale = 1.0 / math.log(m)
        self.vectors = np.zeros((0, 0), dtype=np.float32)
        self.levels: list[int] = []
        self.links: list[dict[int, list[int]]] = []
        self.entry = -1
        self.top_layer = -1
        self.distance_count = 0

    # ------------------------------------------------------------------ build
    def build(self, vectors) -> "HNSWIndex":
        self.vectors = np.asarray(vectors, dtype=np.float32)
        if len(self.vectors) == 0:
            raise ValueError("cannot build an index over zero vectors")
        self.levels = [self._draw_level() for _ in range(len(self.vectors))]
        self.links = [{} for _ in range(len(self.vectors))]
        self.entry = 0
        self.top_layer = self.levels[0]
        for node in range(1, len(self.vectors)):
            self._insert(node)
        return self

    def _draw_level(self) -> int:
        return int(-math.log(max(self.rng.random(), 1e-12)) * self.level_scale)

    def _insert(self, node: int) -> None:
        level = self.levels[node]
        query = self.vectors[node]
        entry = self.entry
        if level < self.top_layer:
            entry = self._descend(query, entry, self.top_layer, level + 1)
        for layer in range(min(level, self.top_layer), -1, -1):
            candidates = self._search_layer(query, [entry], self.ef_construction, layer)
            limit = self.m0 if layer == 0 else self.m
            chosen = candidates[:limit]
            self.links[node][layer] = list(chosen)
            for neighbour in chosen:
                self.links[neighbour].setdefault(layer, []).append(node)
                self._prune(neighbour, layer, limit)
            if candidates:
                entry = candidates[0]
        if level > self.top_layer:
            self.top_layer = level
            self.entry = node

    def _prune(self, node: int, layer: int, limit: int) -> None:
        neighbours = self.links[node][layer]
        if len(neighbours) <= limit:
            return
        scores = self.vectors[neighbours] @ self.vectors[node]
        order = np.argsort(-scores)[:limit]
        self.links[node][layer] = [neighbours[i] for i in order]

    # ----------------------------------------------------------------- search
    def search(self, query, k: int, ef: int):
        if self.entry < 0:
            return np.empty(0, dtype=int)
        if k < 1:
            raise ValueError("k must be positive")
        query = np.asarray(query, dtype=np.float32)
        entry = self._descend(query, self.entry, self.top_layer, 1)
        candidates = self._search_layer(query, [entry], max(ef, k), 0)
        return np.asarray(candidates[:k], dtype=int)

    def _descend(self, query: np.ndarray, entry: int, from_layer: int, to_layer: int) -> int:
        current = entry
        current_score = float(self.vectors[current] @ query)
        for layer in range(from_layer, to_layer - 1, -1):
            improved = True
            while improved:
                improved = False
                for neighbour in self.links[current].get(layer, ()):
                    score = float(self.vectors[neighbour] @ query)
                    self.distance_count += 1
                    if score > current_score:
                        current, current_score, improved = neighbour, score, True
        return current

    def _search_layer(self, query: np.ndarray, entries: list[int], ef: int, layer: int) -> list[int]:
        visited = set(entries)
        frontier: list[tuple[float, int]] = []
        best: list[tuple[float, int]] = []
        for node in entries:
            score = float(self.vectors[node] @ query)
            self.distance_count += 1
            frontier.append((-score, node))
            best.append((score, node))
        heapq.heapify(frontier)
        heapq.heapify(best)

        while frontier:
            negative, node = heapq.heappop(frontier)
            if len(best) >= ef and -negative < best[0][0]:
                break
            for neighbour in self.links[node].get(layer, ()):
                if neighbour in visited:
                    continue
                visited.add(neighbour)
                score = float(self.vectors[neighbour] @ query)
                self.distance_count += 1
                if len(best) < ef or score > best[0][0]:
                    heapq.heappush(frontier, (-score, neighbour))
                    heapq.heappush(best, (score, neighbour))
                    if len(best) > ef:
                        heapq.heappop(best)
        return [node for _, node in sorted(best, key=lambda pair: (-pair[0], pair[1]))]
