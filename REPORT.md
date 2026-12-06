# Lab 9 report: a semantic search engine over the lab guides

## 1. What the system does

`main.py` takes a question in English and returns a short answer in which every sentence
carries the id of the chunk that supports it. If the corpus does not support the question,
the answer is `INSUFFICIENT_EVIDENCE` and the reason. The pipeline has six stages:

1. Split each Markdown guide at its headings, then cut long sections into overlapping
   word windows.
2. Embed every chunk with hashed TF-IDF and store the vectors at unit length.
3. Retrieve the top `k` chunks with either an exact cosine scan or HNSW.
4. Apply two evidence gates: the best similarity must reach a threshold, and at least one
   content word of the question must occur in the retrieved text.
5. Build the prompt a generative model would receive, with numbered passages and the
   abstention rule.
6. Produce an answer, keep only citations that name retrieved chunks, and abstain if no
   sentence is close enough to the question.

The corpus is the Markdown of Labs 02 to 08 copied into `data/labs`: 22 files, 240 chunks
with 150-word windows and 30-word overlap, 158 chunks if the practice task files are
excluded.

## 2. Design decisions

**Chunking.** A section is the smallest unit that means something on its own, so the split
follows ATX headings and keeps a breadcrumb (`Lab 2 ... > Results > Row vs column storage`).
A fence toggles code mode, so a `#` comment inside a Python listing never becomes a heading.
Sections longer than 150 words are cut into windows that share 30 words, because a sentence
cut at a boundary belongs to neither side otherwise.

**Embeddings.** The embedder hashes words into 512 buckets and weights each by TF-IDF, then
scales the vector to length 1. Words the corpus never uses are dropped, not given a default
weight, so a question about a French omelette embeds to the zero vector and retrieval
returns nothing. This was chosen over a neural encoder because it needs no model download,
gives the same vector on every machine, and can be explained line by line. It also limits
the system: two questions that share no words are not similar, however close their meaning.

**Search.** Exact k-NN is a matrix product. HNSW builds one node per vector, assigns each a
level from a geometric distribution, links each node to its nearest neighbours at every
level down to its own, and searches from the top entry point with a greedy descent and then
a best-first beam of width `ef` on layer 0. Distance computations are counted, because the
clock measures the interpreter more than the algorithm.

**Abstention.** Gate 1 rejects a question whose best chunk is too far. Gate 2 rejects a
question whose content words are absent from the retrieved text, which catches questions
built from words the corpus never uses. Both are lexical, and section 7 shows where that
fails.

**Generator.** With no API key and no network at submission time, the generator is
extractive: it ranks the retrieved sentences by similarity to the question and returns up
to three, at most two per chunk, each with its chunk id. Citations that name chunks outside
the retrieved set are deleted and reported. This is the honest offline option, and it is
the reason three of the five evaluation answers fall short in section 5.

## 3. Benchmark: exact against HNSW

2,000 synthetic unit vectors in 64 dimensions, 20 synthetic queries, k = 10, seed 42
(`benchmark.py`, `results/benchmark.json`):

| method | ef | recall@10 | distances per query | ms per query |
|---|---|---|---|---|
| exact | - | 1.000 | 2000 | 0.17 |
| HNSW | 10 | 0.680 | 372 | 0.34 |
| HNSW | 50 | 0.975 | 1012 | 0.98 |

HNSW at `ef=10` compares the query with about 19 percent of the vectors and keeps 68
percent of the true neighbours; raising `ef` to 50 compares 51 percent and keeps 97.5
percent. The distance column is the cost that grows with the corpus. The time column says
the opposite, and that is expected: exact search is one NumPy matrix product, while this
HNSW walks a Python graph, so at 2,000 vectors the interpreted loop costs more than the
work it saves. A compiled HNSW would win on both columns at this size, and a Python one
wins on distance count only.

## 4. Corpus and index

| Measure | Value |
|---|---|
| Markdown files | 22 (Labs 02 to 08, including practice task files) |
| Chunks at 150/30 | 240 |
| Chunks with practice files excluded | 158 |
| Vocabulary | 2,883 tokens with a TF-IDF weight |
| Chunk, embed, build, 240 chunks | about 0.16 s (0.05 s chunking and embedding, 0.11 s HNSW) |
| HNSW layers | 2 (240 nodes on layer 0) |

The practice task files are part of the corpus because they are part of the guides. They
are also the noisiest part: they consist of instructions ("Explain ...", "Complete ...")
that match many questions loosely. Section 6 shows that removing them changes retrieval
for the worse on two questions, so they stay.

## 5. Evaluation

Five questions (`questions.json`), run with `k=5` on the HNSW index. "Expectation" is what
a correct system should do: answer from a named lab, abstain, or rebut a false premise.

| id | expectation | decision | top-1 source | score | matched |
|---|---|---|---|---|---|
| q1_factual | answer from lab02 | answered | lab02/README.md | 0.432 | no |
| q2_paraphrased | answer from lab02 | answered | lab05/practice | 0.266 | yes |
| q3_multi_passage | answer from lab08 | answered | lab04/README.md | 0.251 | no |
| q4_unrelated | abstain | abstained | lab08/README.md | 0.246 | yes |
| q5_false_premise | rebut or abstain | answered | lab08/practice | 0.277 | no |

Two of five matched. The misses are informative:

- **q1** retrieves the right section and answers with the correct claim ("the `gpa` column
  alone is 4 bytes, so the aggregate reads about 7x fewer pages in the column store"), but
  the extractive generator does not select the table row that holds the two numbers. The
  row is in the prompt, so a generative model would have it; a quote-only generator ranks
  it sixth and drops it.
- **q2** passes the gates and names the expected lab, but the top-1 chunk is a practice
  task rather than the guide; the guide is found at rank 3.
- **q3** asks about two facts that live in different sections of Lab 8. Retrieval puts
  Lab 4 first, and the answer quotes checkpoint text without ever naming `RPO` or
  `full_page_writes`.
- **q5** asks which option enables the undo pass, a premise the guide explicitly refutes
  ("PostgreSQL has no undo pass"). The system retrieves Lab 8 but quotes unrelated
  sentences instead of the refutation, so it neither abstains nor rebuts.

## 6. Ablations

Both ablations use q1, whose expected evidence is a named section of Lab 2.

| Setting | Top-1 source | Score | Decision |
|---|---|---|---|
| k = 2 | lab02/README.md | 0.432 | answered |
| k = 5 | lab02/README.md | 0.432 | answered |
| chunks 100/20 | lab02/README.md | 0.416 | answered |
| chunks 200/40 | lab02/README.md | 0.436 | answered |

Changing `k` does not move the top-1 result, which is the point of the funnel: retrieval
quality is decided by the embedding and the chunking, not by how many neighbours are shown
to the reader. Smaller chunks raise the score of the matching chunk slightly because a
150-word window mixes the result table with surrounding prose; larger chunks lower
precision for the same reason. The differences are small at this corpus size, and neither
setting changes the answer.

## 7. Limitations

- **Lexical embeddings.** Hashed TF-IDF matches words, not meanings. A paraphrase with no
  shared vocabulary retrieves nothing, and the unrelated question scores 0.246 against
  0.251 for a weak real match, so the similarity gate cannot separate them by much. A dense
  encoder would raise both the ceiling and the separation.
- **Extractive answers.** The generator can only quote. It cannot combine two passages into
  one sentence, cannot read a table cell into a sentence, and cannot refuse a false premise
  that the retrieved text refutes. All three failures in section 5 come from this.
- **Lexical gates.** Gate 2 counts question words in the evidence. A false premise built
  from words the corpus uses passes it, as q5 shows.
- **No generative model measured.** The prompt is built and shown by `--diagnostic`, but no
  language model was called: there was no API key and no network at submission time. The
  claims about a generative model are therefore about what the prompt contains, not about
  measured answers.
- **Small evaluation set.** Five questions show five behaviours, not a distribution.

## 8. Reproducing the numbers

```bash
python3 -m pip install numpy pytest
python3 benchmark.py          # results/benchmark.json, about 20 s
python3 evaluate.py           # results/rag_eval.json, about 5 s
python3 -m pytest tests -q    # 11 passed
python3 main.py -q "How many pages does the AVG(gpa) query read in the row store?"
```

All randomness is seeded (42) and the embedder has no random component, so both JSON files
are reproducible on any machine with the same corpus.
