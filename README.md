# Practice 9: a sharded, replicated vector store

Course: CSAI302, Lab 9 home practice. The task is to build an in-memory model of a search
service that keeps document embeddings on several machines, with consistent-hash placement,
replicas, a write quorum, scatter-gather k-NN search, repair after a failure, and two-phase
commit for batches.

## Files

| File | What it is |
|---|---|
| `student.py` | The store. One `ShardedVectorStore` class, the two exceptions, and a node/entry record. |
| `test_extra.py` | Six tests I wrote, including two failures in a row and cases the public tests skip. |
| `experiment.py` | Prints the measurements plus the six worked cases from the task. |
| `experiment_output.txt` | Saved output of `python experiment.py`. |
| `results.md` | Report: the six cases, the experiment tables, CAP analysis, invariants, simplifications. |
| `test_student.py` | Public contract, copied unchanged from the course repo. |
| `vector_search.py` | Course module with the HNSW index the experiment uses, copied unchanged. |

## Running it

Python 3.9 or newer and NumPy. From this folder:

```bash
python test_student.py    # 17 public tests
python test_extra.py      # 6 tests of mine
python experiment.py      # about 5 seconds, prints every number in results.md
```

`test_student.py` and `vector_search.py` are verbatim copies from `labs/lab09` of the course
repository, included so that all three commands run from one folder. I did not edit either
file.