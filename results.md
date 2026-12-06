# Practice 9 results

The store is in `student.py`. `test_extra.py` holds six tests I wrote, `experiment.py`
prints the measurements and the worked cases below, and `experiment_output.txt` is its
saved output.

## How the store is represented

A node is a dictionary from document id to an `Entry(version, vector, text)`. The version
is an integer from one process-wide counter, so "newest copy" is a comparison of two
integers. Vectors are stored as float32 after being divided by their length; the original
input is not kept.

The ring is a sorted list of 64-bit blake2b points plus a map from point to node name.
`placement` walks that list clockwise and skips names it already picked. Because the ring
is built only from node names, `fail` and `recover` never change a placement.

`upsert_many` validates the batch, then calls `_phase_one` for the vote (quorum, then the
capacity check on the projected document sets) and `_phase_two` to apply it. Both phases run
over the whole batch before any node is changed, so an exception in either one leaves every
node untouched. The atomicity comes from that ordering, not from an undo log.

## The six required cases

| Case | What I ran | Observed |
|---|---|---|
| 1. Placement, then add a node | 5 documents, `replication=3`, `vnodes=16`, then `add_node("n6")` | Only `d2` moved: `[n5, n4, n3]` became `[n6, n5, n4]`. One copy was written and one was dropped. |
| 2. Read with a node down | `fail` a node outside `d0`'s placement, then `fail` all three replicas of `d0` | First search: `complete=True`, 4 nodes asked, top 3 = `d0, d1, d2`. Second: `complete=False`, `d0` absent, `get` raised `Unavailable`. |
| 3. Write with a replica down, then `recover` | One of three replicas down, write `v2`, recover, then fail the other two | `v2` went to the two live replicas, so `get` returned `v2`; the down replica still held `v1`. `recover` repaired 1 copy, and with the other two replicas of that document down, `get` still returned `v2`. |
| 4. Write without quorum | 2 of 3 replicas down, then `upsert` | `Unavailable`. No node stored anything, and after a recover `get` returned `None`. |
| 5. Batch aborts on a full node | `capacity=3`, batch of 12 | `TransactionAborted: n5 would hold 5 documents, capacity is 3`. `copies()` was empty on every node; a batch of 2 then succeeded. |
| 6. Stale but complete search | `write_quorum=1`, `replication=3` (sequence below) | `complete=True`, score `-1.00` for the new vector where `1.00` was correct, `get` returned `v1`. Once both remaining replicas came back, repair copied `v2` to them, the score was `1.00` and `get` returned `v2`. |

Case 4 is the same rule on the write side. An acknowledged write that reached only one
replica can be missed by the next read, and it disappears with that replica. Requiring
`write_quorum` live replicas puts the write on enough machines to survive `W - 1` failures,
and to be seen by a read set of size `R` whenever `R + W > N`. When that many replicas are
not reachable the store refuses instead of accepting a write it cannot protect.

Case 6 needs the exact sequence. Document `d` sits on `n4, n3, n2`. I wrote `v1` while
all three were up. I failed `n4` and `n3`, so the second write of `v2` was accepted by `n2`
alone, which is legal when `write_quorum=1`. I then failed `n2` and recovered `n4`, the
node that still had the old copy. The read found a live copy, so `complete` was true, but
that copy was `v1`. The newest write was on a node that had failed and had not come back.
When `n3` came back first, `recover(n3)` repaired 0 copies because its copy was already the
newest live one; when `n2` came back, `recover(n2)` repaired 2 copies, the two replicas that
had missed `v2`.

The quorum rule that forbids this is `R + W > N` on the replicas of one document. Here
`N=3`, `W=1`. A reader that checks one replica has `1+1 = 2 <= 3`, and a write set and a
read set of that size can miss each other. With `W=2` a reader needs `R=2` because
`2+2 > 3`, and then every read set shares at least one node with the last write set, so the
newest version is in the answer.

## Experiment

All numbers come from `make_dataset(2000, 32, clusters=20, seed=1)` with `replication=3` and
`write_quorum=2`, run by `experiment.py`. The queries are 60 vectors from seed 5.

Adding a fifth node to four:

| vnodes | copies written to n5 | fraction of copies | ideal 1/(N+1) | documents whose owner list changed |
|---|---|---|---|---|
| 1 | 219 | 0.036 | 0.200 | 0.110 |
| 16 | 1237 | 0.206 | 0.200 | 0.619 |
| 128 | 1204 | 0.201 | 0.200 | 0.602 |

Balance before the add, documents per node out of 6000 copies:

| vnodes | n1 | n2 | n3 | n4 | max/mean |
|---|---|---|---|---|---|
| 1 | 165 | 1951 | 1942 | 1942 | 1.301 |
| 16 | 1257 | 1750 | 1402 | 1591 | 1.167 |
| 128 | 1476 | 1486 | 1519 | 1519 | 1.013 |

With one point per node, a node's share is one random arc of the ring. `n1` drew a short
arc and stores 165 documents, so the new node also receives only 3.6 percent of the copies
instead of 20. Sixteen points already land within one point of the ideal, and 128 points
bring the largest share to 1.3 percent above the mean.

At 16 and 128 points per node, about 60 percent of all documents see `n5` enter their
owner list when it takes over an arc, but each of those documents only gains one copy on
`n5` and loses its last replica. So about 20 percent of the copies are new and 20 percent
are deleted at those two settings; the remaining copies stay where they were.

Per-node HNSW instead of exact local search, 60 queries, `k=10`, recall measured against
the store's exact `search`:

| index | recall@10 | distances per query | fewer than exact |
|---|---|---|---|
| exact | 1.000 | 6000 | 1.00x |
| HNSW ef=10 | 0.925 | 532 | 11.28x |
| HNSW ef=80 | 1.000 | 1381 | 4.34x |

Each node searches its own graph and returns 10 candidates, so the merge step sees at most
50 ids. Exact search compares the query with every live copy, which is 6000 comparisons
here. HNSW at `ef=10` touches about 9 percent as many vectors and loses 7.5 percent of the
true neighbours; at `ef=80` it recovers all of them for 2.6 times the work of `ef=10`.
Counting distance computations rather than seconds keeps the comparison meaningful, since
the HNSW code does its arithmetic in Python loops and NumPy does the exact search in one
matrix product.

## CAP position

During a partition the write side gives up availability: it refuses with `Unavailable`
rather than accept a write that only some replicas would see. The read side gives up
freshness: `search` answers from whatever live copies exist and reports `complete=False`
when some document lost all of its replicas, instead of refusing. `get` is stricter and
raises when no live copy exists, which suits a caller that wants one document and no
partial answer.

`search` returning the newest version it can see does not make it linearizable. Case 6 shows
the gap: the newest version existed, the search said complete, and the answer was old.

`write_quorum` moves the trade-off. Raising it towards `replication` means fewer accepted
writes during a partition, but any read quorum that satisfies `R + W > N` is guaranteed to
see the last write. Lowering it keeps writes available with fewer live replicas and widens
the window for stale reads. The store's read side always asks every live node, so in the
language of the inequality `R` is really the number of live replicas, not a parameter I set.

## Key invariants

- `placement(doc_id)` depends only on the ring: same list before and after any failure.
- For every live node, `copies()[node]` equals the documents whose placement contains it.
- A document is written to every live placement node, or to none.
- Reads return the newest version found on a live node, and `search` reports a document once.
- Versions increase per document, so comparing two copies is enough to pick a winner.
- A repair copies the newest live version forward and never invents a version.

## Known simplifications

- The nodes are objects in one process. The two-phase commit is a pair of methods, not a
  protocol over a network, and a real crash of the process loses the whole store.
- `capacity` counts documents and is checked only when a write arrives. Rebalancing after
  `add_node` can push a node past its capacity.
- A down node keeps its old copies. `recover` repairs the documents it should own and drops
  copies of documents the ring has moved elsewhere. There is no hinted handoff, so if the
  newest copy of a document sits on a down node while a rebalance moves that document, the
  newer version can be lost.
- Reads have no read quorum. Asking every live node is correct and simple, but it costs one
  comparison per live copy.
- Versions are a per-process counter. Two processes writing the same id would need real
  version vectors or a consensus layer such as the Raft model from the lab.
- Vectors are compared with float32 cosine similarity. Ties are broken by document id, so
  results are reproducible.

## Evidence from the test runs

```
$ python test_student.py      # 17 tests, OK
$ python test_extra.py        # 6 tests, OK
$ python experiment.py        # about 4.6 s, output saved in experiment_output.txt
```

The timings differ by a few milliseconds between runs; the pass counts and the experiment
output do not.

`test_extra.py` adds the public contract's missing cases: two failures in a row, a read with
two replicas of one document down, capacity counting replaced documents instead of writes,
an empty text that must survive `get`, `k` larger than the document count, adding then
removing a node, and a batch that must not write its first document when its second one is
short of replicas.