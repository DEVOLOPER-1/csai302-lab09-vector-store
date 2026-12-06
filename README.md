# Lab 9: semantic search and retrieval-augmented answering

A command-line search engine over the Markdown guides of Labs 02 to 08. It splits the
guides into chunks, embeds them, answers a question from the closest chunks with a citation
on every sentence, and says `INSUFFICIENT_EVIDENCE` when the corpus does not support the
question. Retrieval can use an exact cosine scan or an HNSW graph written from scratch.

Everything runs offline: the embedder is hashed TF-IDF, the answer generator is extractive,
and the dependencies are NumPy and the standard library. There is no vector database, no
LLM framework, and no network call.

## Layout

| Path | Content |
|---|---|
| `main.py` | Command line: one question (`-q`), or an interactive loop |
| `benchmark.py` | Exact k-NN against HNSW on synthetic vectors, writes `results/benchmark.json` |
| `evaluate.py` | The five evaluation cases plus two ablations, writes `results/rag_eval.json` |
| `questions.json` | The five questions with expected sources, keywords and expected decisions |
| `src/chunking.py` | Heading-aware sections, then overlapping word windows |
| `src/embed.py` | Hashed TF-IDF embeddings, L2 normalised |
| `src/index.py` | Exact k-NN and a HNSW index with a distance counter |
| `src/rag.py` | Retrieval, evidence gates, prompt, extractive answer, citation check |
| `tests/test_pipeline.py` | 11 offline tests |
| `data/labs/` | The course guides, copied from the course repository |
| `REPORT.md` | Measurements, the two ablations and their interpretation |

## Running it

```bash
python3 -m pip install numpy pytest
python3 main.py -q "How many pages does the AVG(gpa) query read in the row store?"
python3 main.py                     # interactive
python3 benchmark.py                # about 20 s
python3 evaluate.py
python3 -m pytest tests -q
```

`--diagnostic` also prints the exact prompt a generative model would receive.

## What the measurements say

On 2,000 synthetic 64-dimensional vectors and 20 queries, HNSW at `ef=10` reaches
recall@10 = 0.680 using 372 similarity computations per query instead of 2,000, and
`ef=50` reaches 0.975 using 1,012. On the course questions, an extractive generator that
can only quote sentences matches the expected outcome on 3 of 5 cases; retrieval and the
gates behave as intended on the abstention cases. `REPORT.md` gives both tables, the
ablations, and the reason behind each miss.
