"""Tests for the pipeline. Every test runs offline and takes milliseconds except the HNSW one."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.chunking import chunk_corpus, split_sections, windows
from src.embed import HashingEmbedder
from src.index import HNSWIndex, exact_knn
from src.rag import (INSUFFICIENT_EVIDENCE, answer_question, build_prompt, check_gates,
                     key_terms, retrieve, validate_citations)


@pytest.fixture()
def corpus(tmp_path):
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "alpha.md").write_text(
        "# Alpha\n\nThe alpha store keeps 1370 pages and the beta store keeps 196 pages.\n\n"
        "## Detail\n\n```python\n# this hash is not a heading\nvalue = 1\n```\n\n"
        "A checkpoint flushes dirty pages before the log is truncated.\n",
        encoding="utf-8")
    return root


def test_sections_use_headings_and_ignore_code_comments(corpus):
    text = (corpus / "alpha.md").read_text()
    sections = split_sections(text)
    headings = [heading for heading, _ in sections]
    assert any(heading.startswith("Alpha") for heading in headings)
    assert any(heading.startswith("Alpha > Detail") for heading in headings)
    assert not any("this hash" in heading for heading in headings)


def test_windows_overlap_and_validate_arguments():
    words = [f"w{i}" for i in range(10)]
    pieces = list(windows(words, 4, 2))
    assert pieces[0] == words[:4]
    assert pieces[1] == words[2:6]
    assert sum(1 for _ in windows(words, 10, 0)) == 1
    with pytest.raises(ValueError):
        list(windows(words, 4, 4))


def test_chunk_ids_are_unique(corpus):
    chunks = chunk_corpus(corpus)
    assert chunks and len({chunk.chunk_id for chunk in chunks}) == len(chunks)
    assert all(chunk.text.strip() for chunk in chunks)


def test_embedder_normalises_and_drops_unseen_words(corpus):
    chunks = chunk_corpus(corpus)
    embedder = HashingEmbedder(256).fit(chunk.text for chunk in chunks)
    vector = embedder.embed("alpha store pages")
    assert abs(float(np.linalg.norm(vector)) - 1.0) < 1e-6
    assert not embedder.embed("omelette").any()          # nothing in the corpus
    assert np.allclose(vector, embedder.embed("alpha store pages"))


def test_exact_knn_matches_a_full_sort():
    rng = np.random.default_rng(0)
    data = rng.normal(size=(50, 8)).astype(np.float32)
    data /= np.linalg.norm(data, axis=1, keepdims=True)
    query = data[7]
    ids, scores = exact_knn(data, query, 5)
    assert ids[0] == 7 and abs(float(scores[0]) - 1.0) < 1e-5
    best = sorted(range(50), key=lambda i: (-float(data[i] @ query), i))[:5]
    assert ids.tolist() == best


def test_hnsw_finds_most_true_neighbours():
    rng = np.random.default_rng(1)
    data = rng.normal(size=(300, 16)).astype(np.float32)
    data /= np.linalg.norm(data, axis=1, keepdims=True)
    queries = rng.normal(size=(10, 16)).astype(np.float32)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)
    index = HNSWIndex(m=16, ef_construction=100, seed=42).build(data)
    recall = []
    for query in queries:
        truth, _ = exact_knn(data, query, 10)
        got = index.search(query, 10, 50)
        recall.append(len(set(got.tolist()) & set(truth.tolist())) / 10)
    assert np.mean(recall) >= 0.8
    assert index.distance_count > 0


def test_gates_abstain_when_nothing_in_the_corpus_matches(corpus):
    chunks = chunk_corpus(corpus)
    embedder = HashingEmbedder(256).fit(chunk.text for chunk in chunks)
    matrix = embedder.embed_many([chunk.text for chunk in chunks])

    answer = answer_question("What are the ingredients of a French omelette?", embedder,
                             chunks, matrix, k=3)
    assert not answer.passed and answer.text.startswith(INSUFFICIENT_EVIDENCE)

    answer = answer_question("How many pages does the alpha store keep?", embedder, chunks,
                             matrix, k=3)
    assert answer.passed and "1370" in answer.text
    terms = key_terms("How many pages?", embedder.idf)
    assert "pages" in terms and "how" not in terms


def test_gate_rejects_a_weak_match(corpus):
    chunks = chunk_corpus(corpus)
    embedder = HashingEmbedder(256).fit(chunk.text for chunk in chunks)
    matrix = embedder.embed_many([chunk.text for chunk in chunks])
    hits = retrieve(embedder, chunks, matrix, "checkpoint log", 3)
    passed, reason = check_gates("checkpoint log", hits, embedder.idf, min_score=0.99)
    assert not passed and "below" in reason


def test_citations_outside_the_retrieved_set_are_dropped(corpus):
    chunks = chunk_corpus(corpus)
    embedder = HashingEmbedder(256).fit(chunk.text for chunk in chunks)
    matrix = embedder.embed_many([chunk.text for chunk in chunks])
    hits = retrieve(embedder, chunks, matrix, "alpha store pages", 2)
    text, stripped = validate_citations(f"keeps 1370 pages [{hits[0].chunk.chunk_id}] and "
                                        f"[invented_id]", hits)
    assert hits[0].chunk.chunk_id in text
    assert "invented_id" not in text and stripped == ["invented_id"]


def test_prompt_names_the_sources_and_the_abstention_rule(corpus):
    chunks = chunk_corpus(corpus)
    embedder = HashingEmbedder(256).fit(chunk.text for chunk in chunks)
    matrix = embedder.embed_many([chunk.text for chunk in chunks])
    hits = retrieve(embedder, chunks, matrix, "alpha store pages", 2)
    prompt = build_prompt("How many pages?", hits)
    assert "INSUFFICIENT_EVIDENCE" in prompt
    assert hits[0].chunk.chunk_id in prompt


def test_pipeline_answers_from_a_directory(corpus):
    from main import ask, build_pipeline
    pipeline = build_pipeline(str(corpus), method="hnsw")
    answer = ask("How many pages does the beta store keep?", pipeline, k=3)
    assert answer.passed and "196" in answer.text
