"""Measurements and the required worked cases for Practice 9.

    python experiment.py

Part 1 and 2 use the store as a ring and report what adding a node costs.
Part 3 compares the store's exact scatter-gather search with per-node HNSW indexes.
Part 4 walks through the six cases from the task description and prints what happens.
"""

import numpy as np

from student import ShardedVectorStore, TransactionAborted, Unavailable
from vector_search import HNSWIndex, make_dataset

DOCS = 2000
DIM = 32
NODES4 = ["n1", "n2", "n3", "n4"]


def build_store(vnodes: int, nodes=NODES4) -> tuple[ShardedVectorStore, np.ndarray]:
    data = make_dataset(DOCS, DIM, clusters=20, seed=1)
    store = ShardedVectorStore(nodes, DIM, replication=3, write_quorum=2, vnodes=vnodes)
    for i, vector in enumerate(data):
        store.upsert(f"doc{i:04d}", vector)
    return store, data


def moved_copies() -> None:
    print("1. Adding a fifth node to four nodes: which copies have to move?")
    print(f"   {DOCS} documents, dim {DIM}, replication 3, {len(NODES4)} nodes before the add")
    print()
    print(f"   {'vnodes':>6}  {'copies on n5':>12}  {'fraction':>8}  {'ideal 1/(N+1)':>13}  {'docs that changed':>17}")
    for vnodes in (1, 16, 128):
        store, _ = build_store(vnodes)
        before = {doc_id: tuple(store.placement(doc_id)) for doc_id in store.written}
        total = sum(len(docs) for docs in store.copies().values())
        on_new = store.add_node("n5")
        changed = sum(1 for doc_id in before if tuple(store.placement(doc_id)) != before[doc_id])
        print(f"   {vnodes:>6}  {on_new:>12}  {on_new / total:>8.3f}  {1 / 5:>13.3f}  "
              f"{changed / len(before):>17.3f}")
    print()
    print("   The ideal is the new node's fair share of the ring, 1/(N+1) = 0.20. A copy written")
    print("   to n5 also means one old copy is dropped, so more documents change owner list")
    print("   than the copy count suggests.")
    print()


def balance() -> None:
    print("2. Per-node document counts before the add (balance)")
    print(f"   {'vnodes':>6}  {'n1':>6}  {'n2':>6}  {'n3':>6}  {'n4':>6}  {'max/mean':>8}")
    for vnodes in (1, 16, 128):
        store, _ = build_store(vnodes)
        counts = [len(docs) for docs in store.copies().values()]
        print(f"   {vnodes:>6}  " + "  ".join(f"{c:>6}" for c in counts)
              + f"  {max(counts) / (sum(counts) / len(counts)):>8.3f}")
    print()
    print("   One point per node on the ring is a lottery: n1 owns a tiny arc and stores far less")
    print("   than its share. With 128 points per node the arcs even out.")
    print()


def ann_search() -> None:
    print("3. Per-node HNSW instead of exact local search")
    store, data = build_store(vnodes=64)
    vectors = {f"doc{i:04d}": vector for i, vector in enumerate(data)}
    queries = make_dataset(60, DIM, clusters=20, seed=5)

    truth, exact_distances = [], 0
    for query in queries:
        answer = store.search(query, 10)
        truth.append([doc_id for doc_id, _ in answer["results"]])
        exact_distances += answer["distances"]

    indexes = {}
    for name, doc_ids in store.copies().items():
        ids = sorted(doc_ids)
        index = HNSWIndex(DIM, M=12, ef_construction=80, seed=0).build(
            np.stack([vectors[doc_id] for doc_id in ids]))
        index.distance_count = 0            # building is not part of query cost
        indexes[name] = (ids, index)

    print(f"   {'ef':>4}  {'recall@10':>9}  {'distances/query':>15}  {'vs exact':>9}")
    print(f"   {'-':>4}  {1.0:>9.3f}  {exact_distances / len(queries):>15.0f}  {1.0:>9.2f}x")
    for ef in (10, 80):
        recalls, total = [], 0
        for query in queries:
            unit = query / np.linalg.norm(query)
            found = {}
            for ids, index in indexes.values():
                for local in index.search(query, 10, ef):
                    doc_id = ids[local]
                    found[doc_id] = max(found.get(doc_id, -2.0), float(vectors[doc_id] @ unit))
            merged = sorted(found.items(), key=lambda pair: (-pair[1], pair[0]))[:10]
            found_ids = {doc_id for doc_id, _ in merged}
            recalls.append(len(found_ids & set(truth[len(recalls)])) / 10)
        for _, index in indexes.values():
            total += index.distance_count
            index.distance_count = 0
        print(f"   {ef:>4}  {np.mean(recalls):>9.3f}  {total / len(queries):>15.0f}  "
              f"{exact_distances / total:>9.2f}x")
    print()
    print("   Exact search compares the query with every live copy, about 6000 of them.")
    print("   HNSW visits a small part of the graph, so it is cheaper and misses a few answers.")
    print("   A larger ef is more accurate and costs more distances.")
    print()


def case_placements() -> None:
    print("4. The six required cases")
    print()
    print("   Case 1: five documents on five nodes, then add n6")
    store = ShardedVectorStore(["n1", "n2", "n3", "n4", "n5"], 4, replication=3, vnodes=16)
    for i in range(5):
        store.upsert(f"d{i}", np.array([1.0, i + 1.0, 0.5, 0.0]))
    before = {doc_id: store.placement(doc_id) for doc_id in store.written}
    print("     before:", {doc_id: before[doc_id] for doc_id in sorted(before)})
    moved = store.add_node("n6")
    after = {doc_id: store.placement(doc_id) for doc_id in sorted(before)}
    print("     after: ", after)
    print(f"     {moved} copy written; moved documents: "
          f"{[doc_id for doc_id in sorted(before) if before[doc_id] != after[doc_id]]}")
    print()


def case_search_down() -> None:
    print("   Case 2: search with a node down, then with every replica of one document down")
    store = ShardedVectorStore(["n1", "n2", "n3", "n4", "n5"], 4, replication=3, vnodes=16)
    for i in range(6):
        store.upsert(f"d{i}", np.array([1.0, float(i), 1.0, 0.0]), f"text {i}")
    query = np.array([1.0, 0.0, 1.0, 0.0])
    spare = next(name for name in "n1 n2 n3 n4 n5".split() if name not in store.placement("d0"))
    store.fail(spare)
    answer = store.search(query, 3)
    print(f"     {spare} down: complete={answer['complete']} nodes={answer['nodes_asked']} "
          f"top={[doc_id for doc_id, _ in answer['results']]}")
    for name in store.placement("d0"):
        store.fail(name)
    answer = store.search(query, 3)
    print(f"     all replicas of d0 down: complete={answer['complete']} "
          f"d0 in results={'d0' in [doc_id for doc_id, _ in answer['results']]}")
    try:
        store.get("d0")
    except Unavailable as error:
        print(f"     get('d0') -> Unavailable: {error}")
    print()


def case_repair() -> None:
    print("   Case 3: write while one replica is down, then recover")
    store = ShardedVectorStore(["n1", "n2", "n3", "n4", "n5"], 4, replication=3, vnodes=16)
    store.upsert("d", np.array([1.0, 0.0, 0.0, 0.0]), "v1")
    down = store.placement("d")[0]
    store.fail(down)
    written = store.upsert("d", np.array([0.0, 1.0, 0.0, 0.0]), "v2")
    print(f"     {down} down; v2 written to {written}; get -> {store.get('d')!r}")
    print(f"     recover({down}) repaired {store.recover(down)} copy; get -> {store.get('d')!r}")
    for name in store.placement("d"):
        if name != down:
            store.fail(name)
    print(f"     the other two replicas down: get -> {store.get('d')!r} (from the repaired copy)")
    print()


def case_unavailable() -> None:
    print("   Case 4: a write that cannot reach the quorum")
    store = ShardedVectorStore(["n1", "n2", "n3", "n4", "n5"], 4, replication=3, write_quorum=2,
                               vnodes=16)
    placement = store.placement("d")
    store.fail(placement[0])
    store.fail(placement[1])
    try:
        store.upsert("d", np.array([1.0, 0.0, 0.0, 0.0]), "never")
    except Unavailable as error:
        print(f"     2 of 3 replicas down -> Unavailable: {error}")
    print(f"     stored copies: {store.copies()}")
    store.recover(placement[0])
    print(f"     after one recover, get('d') -> {store.get('d')!r}")
    print()


def case_capacity() -> None:
    print("   Case 5: a batch that aborts because a node is full (capacity 3)")
    store = ShardedVectorStore(["n1", "n2", "n3", "n4", "n5"], 4, replication=2, write_quorum=1,
                               capacity=3, vnodes=16)
    batch = [(f"d{i}", np.array([1.0, float(i), 0.0, 1.0]), "") for i in range(12)]
    try:
        store.upsert_many(batch)
    except TransactionAborted as error:
        print(f"     batch of 12 -> TransactionAborted: {error}")
    print(f"     copies after the abort: {store.copies()}")
    print(f"     two documents fit: {sorted(store.upsert_many(batch[:2]))}")
    print()


def case_stale_read() -> None:
    print("   Case 6: write quorum 1, replication 3, and a stale but 'complete' search")
    store = ShardedVectorStore(["n1", "n2", "n3", "n4", "n5"], 4, replication=3,
                               write_quorum=1, vnodes=16)
    old = np.array([1.0, 0.0, 0.0, 0.0])
    new = -old
    store.upsert("d", old, "v1")
    first, second, third = store.placement("d")
    store.fail(first)
    store.fail(second)
    written = store.upsert("d", new, "v2")
    print(f"     {first}, {second} down; v2 accepted on {written}")
    store.fail(third)
    store.recover(first)
    answer = store.search(new, 1)
    print(f"     {third} down too, {first} recovered with the old copy:")
    print(f"       search(new vector): complete={answer['complete']} "
          f"score={answer['results'][0][1]:.2f} (1.00 would be v2), get -> {store.get('d')!r}")
    store.recover(second)
    print(f"     recover({third}) repaired {store.recover(third)} copies")
    answer = store.search(new, 1)
    print(f"       now: complete={answer['complete']} score={answer['results'][0][1]:.2f}, "
          f"get -> {store.get('d')!r}")
    print()
    print("     The read found a live copy, so it calls itself complete, but the newest write")
    print("     was on a node that had failed. R + W > N would rule this out: with N=3, W=1")
    print("     a reader would need R=3, and with W=2 two replicas are enough because")
    print("     R=2 + W=2 = 4 > 3 forces the read set and the last write set to overlap.")
    print()


def main() -> None:
    print(__doc__.strip().splitlines()[0])
    print()
    moved_copies()
    balance()
    ann_search()
    case_placements()
    case_search_down()
    case_repair()
    case_unavailable()
    case_capacity()
    case_stale_read()


if __name__ == "__main__":
    main()