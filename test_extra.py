"""Extra tests for Practice 9. These are mine; test_student.py is the public contract."""

import unittest

import numpy as np

from student import ShardedVectorStore, TransactionAborted, Unavailable

NODES = ["n1", "n2", "n3", "n4", "n5"]
DIM = 8


def vector(seed: int):
    return np.random.default_rng(seed).normal(size=DIM)


def holds(store, doc_id):
    """Every node that actually stores the document, up or down."""
    return sorted(name for name, docs in store.copies().items() if doc_id in docs)


class TwoFailuresInARow(unittest.TestCase):
    def test_second_failure_blocks_the_write_and_recover_repairs_it(self):
        store = ShardedVectorStore(NODES, DIM, vnodes=16)
        store.upsert("a", vector(1), "a1")
        first, second, third = store.placement("a")
        store.fail(first)
        store.fail(second)                      # second failure in a row

        self.assertEqual(store.live_nodes(), sorted(set(NODES) - {first, second}))
        with self.assertRaises(Unavailable):
            store.upsert("a", vector(2), "a2")
        self.assertEqual(store.get("a"), "a1")  # nothing was written

        store.recover(first)                    # one replica comes back
        self.assertEqual(store.get("a"), "a1")
        store.upsert("a", vector(2), "a2")      # quorum is 2 again
        self.assertEqual(store.get("a"), "a2")
        store.recover(second)
        self.assertEqual(holds(store, "a"), sorted(store.placement("a")))
        self.assertEqual(store.get("a"), "a2")


class PartialFailureReads(unittest.TestCase):
    def test_search_stays_complete_with_two_replicas_of_a_document_down(self):
        store = ShardedVectorStore(NODES, DIM, vnodes=16)
        docs = {f"d{i}": vector(i) for i in range(30)}
        for doc_id, vec in docs.items():
            store.upsert(doc_id, vec, doc_id)

        placement = store.placement("d7")
        store.fail(placement[1])
        store.fail(placement[2])
        answer = store.search(docs["d7"], 3)

        self.assertTrue(answer["complete"])
        self.assertEqual(answer["results"][0][0], "d7")
        self.assertAlmostEqual(answer["results"][0][1], 1.0, places=5)
        self.assertEqual(store.get("d7"), "d7")


class CapacityCountsDocuments(unittest.TestCase):
    def test_overwriting_the_same_id_never_fills_a_node(self):
        store = ShardedVectorStore(["n1", "n2", "n3"], DIM, replication=1, write_quorum=1,
                                   capacity=1, vnodes=16)
        for i in range(5):
            store.upsert("d0", vector(i), f"text {i}")
        self.assertEqual(holds(store, "d0"), store.placement("d0"))
        self.assertEqual(store.get("d0"), "text 4")
        self.assertEqual(sum(len(docs) for docs in store.copies().values()), 1)

        twin = next(f"x{i}" for i in range(100)
                    if store.placement(f"x{i}") == store.placement("d0"))
        with self.assertRaises(TransactionAborted):   # the node already holds its one document
            store.upsert(twin, vector(9))
        self.assertEqual(sum(len(docs) for docs in store.copies().values()), 1)


class EmptyTextAndWideSearch(unittest.TestCase):
    def test_empty_text_is_a_real_value_and_k_can_exceed_the_document_count(self):
        store = ShardedVectorStore(NODES, DIM, vnodes=16)
        for i in range(3):
            store.upsert(f"d{i}", vector(i), f"text {i}")
        store.upsert("d9", vector(9), "")

        self.assertEqual(store.get("d9"), "")        # stored, not missing
        self.assertIsNone(store.get("never-written"))
        answer = store.search(vector(0), 50)
        self.assertEqual(len(answer["results"]), 4)
        self.assertTrue(answer["complete"])


class AddThenRemoveIsANoOp(unittest.TestCase):
    def test_removing_the_node_we_just_added_restores_every_placement(self):
        store = ShardedVectorStore(NODES, DIM, vnodes=32)
        for i in range(40):
            store.upsert(f"d{i}", vector(i), str(i))
        before = {f"d{i}": store.placement(f"d{i}") for i in range(40)}

        self.assertGreater(store.add_node("n6"), 0)
        store.remove_node("n6")

        self.assertNotIn("n6", store.copies())
        self.assertEqual({f"d{i}": store.placement(f"d{i}") for i in range(40)}, before)
        for i in range(40):
            self.assertIn(f"d{i}", store.copies()[store.placement(f"d{i}")[0]])
            self.assertEqual(store.get(f"d{i}"), str(i))


class BatchQuorumIsCheckedBeforeAnythingIsWritten(unittest.TestCase):
    def test_a_batch_aborts_completely_when_its_second_document_is_short_of_replicas(self):
        store = ShardedVectorStore(NODES, DIM, vnodes=16)
        target = store.placement("b")
        store.fail(target[0])
        store.fail(target[1])
        with self.assertRaises(Unavailable):
            store.upsert_many([("a", vector(1), "a"), ("b", vector(2), "b")])
        self.assertEqual(sum(len(docs) for docs in store.copies().values()), 0)
        self.assertIsNone(store.get("a"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
