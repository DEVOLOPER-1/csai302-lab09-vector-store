"""Offline text embeddings: hashed TF-IDF, deterministic and dependency-free.

Words unseen in the corpus are dropped, so a question full of words the labs never use
embeds to the zero vector and retrieval refuses it instead of guessing.
"""

from __future__ import annotations

import hashlib
import math
import re

import numpy as np

TOKEN = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def features(text: str) -> list[str]:
    """Unigrams plus adjacent word pairs, so "column store" is a feature of its own."""
    words = tokenize(text)
    return words + [f"{first} {second}" for first, second in zip(words, words[1:])]


class HashingEmbedder:
    """TF-IDF weights hashed into a fixed number of buckets, then scaled to length 1."""

    def __init__(self, dim: int = 512):
        if dim < 16:
            raise ValueError("dim must be at least 16")
        self.dim = dim
        self.idf: dict[str, float] = {}

    def fit(self, texts) -> "HashingEmbedder":
        counts: dict[str, int] = {}
        n = 0
        for text in texts:
            n += 1
            for word in set(tokenize(text)):
                counts[word] = counts.get(word, 0) + 1
        self.idf = {word: math.log((1 + n) / (1 + df)) + 1.0 for word, df in counts.items()}
        return self

    def _bucket(self, word: str) -> int:
        digest = hashlib.blake2b(word.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") % self.dim

    def embed(self, text: str) -> np.ndarray:
        vector = np.zeros(self.dim, dtype=np.float32)
        counts: dict[str, int] = {}
        for word in tokenize(text):
            if word in self.idf:                 # unseen words carry no weight
                counts[word] = counts.get(word, 0) + 1
        for word, count in counts.items():
            vector[self._bucket(word)] += (1.0 + math.log(count)) * self.idf[word]
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    def embed_many(self, texts) -> np.ndarray:
        return np.stack([self.embed(t) for t in texts]) if len(texts) else np.zeros((0, self.dim),
                                                                                   dtype=np.float32)
