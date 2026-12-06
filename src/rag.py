"""Retrieval, evidence gates, prompt construction and an extractive answer.

A question is answered only if two gates pass: the best retrieved chunk must reach the
similarity threshold, and at least `min_overlap` of the question's known key terms must
occur in the retrieved passages. Otherwise the pipeline abstains with INSUFFICIENT_EVIDENCE,
which is the honest output when the corpus does not support the question.
"""

from __future__ import annotations

import re
from collections import namedtuple
from dataclasses import dataclass, field

import numpy as np

from src.chunking import Chunk
from src.embed import tokenize
from src.index import exact_knn

INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"

STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "with", "from", "that", "this", "these", "those",
    "what", "which", "when", "where", "why", "how", "does", "did", "can", "could", "should",
    "would", "there", "their", "them", "then", "than", "into", "about", "between", "both",
    "each", "more", "most", "some", "any", "all", "not", "but", "you", "your", "its", "has",
    "have", "had", "use", "used", "using", "one", "two", "also", "only", "according",
}

SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
MIN_SENTENCE_WORDS = 4


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


@dataclass
class Answer:
    question: str
    text: str
    hits: list[Hit] = field(default_factory=list)
    passed: bool = False
    reason: str = ""
    prompt: str = ""


def key_terms(question: str, idf: dict[str, float]) -> list[str]:
    """Content words of the question that the corpus knows; unseen words cannot be matched."""
    words = [w for w in tokenize(question) if len(w) >= 3 and w not in STOPWORDS]
    return [w for w in dict.fromkeys(words) if w in idf]


def retrieve(embedder, chunks: list[Chunk], matrix: np.ndarray, question: str, k: int,
             method: str = "exact", index=None, ef: int = 50) -> list[Hit]:
    query = embedder.embed(question)
    if not query.any() or len(chunks) == 0:
        return []
    if method == "exact":
        ids, scores = exact_knn(matrix, query, k)
        return [Hit(chunks[int(i)], float(s)) for i, s in zip(ids, scores)]
    if method == "hnsw" and index is not None:
        ids = index.search(query, k, ef)
        return [Hit(chunks[int(i)], float(matrix[int(i)] @ query)) for i in ids]
    raise ValueError("method must be 'exact' or 'hnsw' with an index")


def check_gates(question: str, hits: list[Hit], idf: dict[str, float],
                min_score: float = 0.25, min_overlap: int = 1):
    if not hits:
        return False, "nothing was retrieved"
    if hits[0].score < min_score:
        return False, f"best similarity {hits[0].score:.3f} is below {min_score:.2f}"
    terms = key_terms(question, idf)
    if not terms:
        return False, "the question contains no word the corpus knows"
    evidence = " ".join(hit.chunk.text.lower() for hit in hits)
    matched = [term for term in terms if term in evidence]
    if len(matched) < min_overlap:
        return False, (f"{len(matched)} of {len(terms)} key terms occur in the retrieved "
                       f"passages: {matched or 'none'}")
    return True, f"gates passed ({len(matched)} of {len(terms)} key terms)"


def build_prompt(question: str, hits: list[Hit], max_words: int = 220) -> str:
    blocks = []
    for position, hit in enumerate(hits, start=1):
        words = hit.chunk.text.split()
        text = " ".join(words[:max_words])
        blocks.append(f"[{position}] ({hit.chunk.chunk_id}) {hit.chunk.source} :: "
                      f"{hit.chunk.heading}\n{text}")
    return ("Answer only from the passages below. Cite the id in square brackets after every "
            "claim. If the passages do not answer the question, write INSUFFICIENT_EVIDENCE.\n\n"
            + "\n\n".join(blocks)
            + f"\n\nQuestion: {question}")


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE.split(text)
            if len(part.split()) >= MIN_SENTENCE_WORDS]


Row = namedtuple("Row", "score sentence chunk_id")


def _units(hits, embedder, query):
    """(score, sentence, chunk_id) for every sentence of the given chunks."""
    for hit in hits:
        for sentence in _sentences(hit.chunk.text):
            yield float(embedder.embed(sentence) @ query), sentence, hit.chunk.chunk_id


def extract_answer(question: str, hits: list[Hit], embedder, limit: int = 3,
                   min_score: float = 0.20) -> str:
    """The offline generator: the retrieved sentences closest to the question, with citations."""
    query = embedder.embed(question)
    ranked = sorted(_units(hits, embedder, query), key=lambda item: (-item[0], item[1]))

    chosen: list[str] = []
    seen: set[str] = set()
    per_chunk: dict[str, int] = {}
    for score, sentence, chunk_id in ranked:
        if score < min_score or len(chosen) == limit:
            break
        fingerprint = sentence.lower()[:60]
        if fingerprint in seen or per_chunk.get(chunk_id, 0) >= 2:
            continue
        seen.add(fingerprint)
        per_chunk[chunk_id] = per_chunk.get(chunk_id, 0) + 1
        chosen.append(f"{sentence} [{chunk_id}]")
    if hits:
        row = _best_table_row(hits[0], embedder, query, min_score)
        if row is not None and row.sentence.lower()[:60] not in seen:
            chosen.append(f"{row.sentence} [{row.chunk_id}]")
    return " ".join(chosen).strip()


def _best_table_row(hit, embedder, query, min_score: float) -> Row | None:
    """Result numbers sit in table rows, so the best row of the top chunk is quoted too."""
    rows = [Row(score, sentence, chunk_id)
            for score, sentence, chunk_id in _units([hit], embedder, query)
            if sentence.lstrip().startswith("|") and sentence.count("|") >= 3
            and score >= min_score]
    return max(rows, key=lambda row: row.score, default=None)


def validate_citations(text: str, hits: list[Hit]) -> tuple[str, list[str]]:
    """Drop any bracketed id that was not retrieved; report what was dropped."""
    allowed = {hit.chunk.chunk_id for hit in hits}
    stripped: list[str] = []

    def replace(match):
        identifier = match.group(1)
        if identifier in allowed:
            return match.group(0)
        stripped.append(identifier)
        return ""

    return re.sub(r"\[([a-z0-9_]+)\]", replace, text).strip(), stripped


def answer_question(question: str, embedder, chunks, matrix, k: int = 5, method: str = "exact",
                    index=None, ef: int = 50, min_score: float = 0.25,
                    min_overlap: int = 1) -> Answer:
    if not question.strip():
        raise ValueError("question must not be empty")
    hits = retrieve(embedder, chunks, matrix, question, k, method=method, index=index, ef=ef)
    passed, reason = check_gates(question, hits, embedder.idf, min_score, min_overlap)
    result = Answer(question=question, text="", hits=hits, passed=passed, reason=reason,
                    prompt=build_prompt(question, hits))
    if not passed:
        result.text = f"{INSUFFICIENT_EVIDENCE}: {reason}"
        return result
    text = extract_answer(question, hits, embedder)
    text, stripped = validate_citations(text, hits)
    if not text:
        result.passed = False
        result.reason = "the generator produced no sentence above the answer threshold"
        result.text = f"{INSUFFICIENT_EVIDENCE}: {result.reason}"
        return result
    result.text = text
    if stripped:
        result.reason += f"; dropped invented citations: {stripped}"
    return result
