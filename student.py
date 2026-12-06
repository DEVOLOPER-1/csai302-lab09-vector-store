"""Practice 9: a sharded, replicated vector store.

Everything runs in one Python process. A node is a dictionary of documents plus an
up/down flag. A consistent-hash ring decides where each document belongs, writes go
to a quorum of the live replicas, and batches use a two-phase commit so that a full
node can stop the whole batch before anything is stored.
"""

from __future__ import annotations

import bisect
import hashlib
from collections import namedtuple

import numpy as np


class Unavailable(Exception):
    """Not enough live replicas to accept a write, or no live copy to serve a read."""


class TransactionAborted(Exception):
    """A batch was rejected; no node kept any part of it."""


# One stored document: the version orders copies, the vector is unit length.
Entry = namedtuple("Entry", "version vector text")


def stable_hash(text: str) -> int:
    """64-bit hash that is the same on every run and every machine (unlike hash())."""
    return int.from_bytes(hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest(), "big")


class _Node:
    """One machine: its name, whether it is up, and the documents it stores."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.up = True
        self.docs: dict[str, Entry] = {}


class ShardedVectorStore:
    """Consistent-hash placement, replicated writes, scatter-gather k-NN, 2PC batches."""

    def __init__(self, nodes, dim: int, *, replication: int = 3, write_quorum: int = 2,
                 vnodes: int = 64, capacity: int | None = None):
        names = list(nodes)
        if not names or len(names) != len(set(names)):
            raise ValueError("node names must be distinct and non-empty")
        if any(not isinstance(name, str) or not name for name in names):
            raise ValueError("node names must be distinct and non-empty")
        if type(dim) is not int or dim <= 0:
            raise ValueError("dim must be a positive integer")
        if not 1 <= write_quorum <= replication <= len(names):
            raise ValueError("need 1 <= write_quorum <= replication <= number of nodes")
        if type(vnodes) is not int or vnodes < 1:
            raise ValueError("vnodes must be a positive integer")
        if capacity is not None and (type(capacity) is not int or capacity < 1):
            raise ValueError("capacity must be a positive integer or None")

        self.dim = dim
        self.replication = replication
        self.write_quorum = write_quorum
        self.capacity = capacity
        self.vnodes = vnodes

        self.nodes = {name: _Node(name) for name in names}
        self.points: list[int] = []          # sorted ring positions
        self.owner: dict[int, str] = {}      # ring position -> node name
        for name in names:
            self._ring_add(name)

        self.written: set[str] = set()       # every id that was ever written
        self.clock = 0                       # source of version numbers

    # ------------------------------------------------------------- the ring
    def _ring_add(self, name: str) -> None:
        for i in range(self.vnodes):
            point = stable_hash(f"{name}#{i}")
            salt = 0
            while point in self.owner:       # a 64-bit collision; rehash with a salt
                salt += 1
                point = stable_hash(f"{name}#{i}#{salt}")
            self.owner[point] = name
            bisect.insort(self.points, point)

    def _ring_remove(self, name: str) -> None:
        self.points = [point for point in self.points if self.owner[point] != name]
        self.owner = {point: node for point, node in self.owner.items() if node != name}

    def placement(self, doc_id: str) -> list[str]:
        """The `replication` distinct nodes clockwise from the document's hash."""
        start = bisect.bisect_left(self.points, stable_hash(doc_id))
        chosen: list[str] = []
        step = 0
        while len(chosen) < self.replication:
            node = self.owner[self.points[(start + step) % len(self.points)]]
            if node not in chosen:
                chosen.append(node)
            step += 1
        return chosen

    # ----------------------------------------------------------- validation
    def _check_id(self, doc_id) -> None:
        if not isinstance(doc_id, str) or not doc_id:
            raise ValueError("document id must be a non-empty string")

    def _unit_vector(self, vector) -> np.ndarray:
        """Check a vector and return it scaled to length 1."""
        array = np.asarray(vector, dtype=np.float64)
        if array.shape != (self.dim,):
            raise ValueError(f"vector must have exactly {self.dim} values")
        if not np.all(np.isfinite(array)):
            raise ValueError("vector values must be finite")
        norm = float(np.linalg.norm(array))
        if norm == 0.0:
            raise ValueError("vector must not be all zeros")
        return (array / norm).astype(np.float32)

    # ------------------------------------------------------------- writes
    def upsert(self, doc_id: str, vector, text: str = "") -> list[str]:
        """A one-item atomic batch; returns the live nodes that received the write."""
        return self.upsert_many([(doc_id, vector, text)])[doc_id]

    def upsert_many(self, items) -> dict[str, list[str]]:
        plan = self._validate_batch(items)
        if not plan:
            return {}
        targets = self._phase_one(plan)      # vote: quorum and capacity
        return self._phase_two(plan, targets)  # apply, all or nothing

    def _validate_batch(self, items) -> list[tuple[str, np.ndarray, str]]:
        plan: list[tuple[str, np.ndarray, str]] = []
        seen: set[str] = set()
        for item in items:
            doc_id, vector = item[0], item[1]
            text = item[2] if len(item) > 2 else ""
            self._check_id(doc_id)
            if doc_id in seen:
                raise ValueError(f"duplicate document id in one batch: {doc_id!r}")
            seen.add(doc_id)
            plan.append((doc_id, self._unit_vector(vector), text))
        return plan

    def _phase_one(self, plan) -> dict[str, list[str]]:
        """Every node votes. Any NO stops the batch before a single write."""
        targets: dict[str, list[str]] = {}
        for doc_id, _, _ in plan:
            live = [name for name in self.placement(doc_id) if self.nodes[name].up]
            if len(live) < self.write_quorum:
                raise Unavailable(f"only {len(live)} live replicas for {doc_id!r}, "
                                  f"write quorum is {self.write_quorum}")
            targets[doc_id] = live

        if self.capacity is not None:
            incoming: dict[str, set[str]] = {}
            for doc_id, live in targets.items():
                for name in live:
                    incoming.setdefault(name, set()).add(doc_id)
            for name, doc_ids in incoming.items():
                after = set(self.nodes[name].docs) | doc_ids
                if len(after) > self.capacity:
                    raise TransactionAborted(f"{name} would hold {len(after)} documents, "
                                             f"capacity is {self.capacity}")
        return targets

    def _phase_two(self, plan, targets) -> dict[str, list[str]]:
        """The decision was COMMIT: every involved node applies its share."""
        written: dict[str, list[str]] = {}
        for doc_id, vector, text in plan:
            self.clock += 1
            entry = Entry(self.clock, vector, text)
            for name in targets[doc_id]:
                self.nodes[name].docs[doc_id] = entry
            self.written.add(doc_id)
            written[doc_id] = list(targets[doc_id])
        return written

    # -------------------------------------------------------------- reads
    def get(self, doc_id: str):
        """The newest text on a live node, or None if the id was never written."""
        newest = None
        for node in self.nodes.values():
            if not node.up:
                continue
            entry = node.docs.get(doc_id)
            if entry is not None and (newest is None or entry.version > newest.version):
                newest = entry
        if newest is not None:
            return newest.text
        if any(doc_id in node.docs for node in self.nodes.values()):
            raise Unavailable(f"every copy of {doc_id!r} is on a down node")
        return None

    def ask_node(self, node: _Node, query: np.ndarray, k: int):
        """One replica's local answer: its top k (id, score) pairs, best first."""
        ids = list(node.docs)
        matrix = np.stack([node.docs[doc_id].vector for doc_id in ids])
        scores = matrix @ query
        return sorted(zip(ids, scores.tolist()), key=lambda pair: (-pair[1], pair[0]))[:k]

    def search(self, query, k: int) -> dict:
        if type(k) is not int or k <= 0:
            raise ValueError("k must be a positive integer")
        q = self._unit_vector(query)
        live = [node for node in self.nodes.values() if node.up]

        newest: dict[str, tuple[int, float]] = {}   # id -> (version, score)
        distances = 0
        for node in live:
            if not node.docs:
                continue
            local = self.ask_node(node, q, k)
            distances += len(node.docs)
            for doc_id, score in local:
                version = node.docs[doc_id].version
                if doc_id not in newest or version > newest[doc_id][0]:
                    newest[doc_id] = (version, score)

        ranked = sorted(newest.items(), key=lambda pair: (-pair[1][1], pair[0]))[:k]
        live_docs = set()
        for node in live:
            live_docs.update(node.docs)
        return {
            "results": [(doc_id, score) for doc_id, (_, score) in ranked],
            "complete": self.written <= live_docs,
            "nodes_asked": len(live),
            "distances": distances,
        }

    # -------------------------------------------------- membership and repair
    def fail(self, name: str) -> None:
        self.nodes[name].up = False          # KeyError for an unknown name

    def recover(self, name: str) -> int:
        node = self.nodes[name]              # KeyError for an unknown name
        node.up = True
        repaired = self._repair(doc for doc in self.written if name in self.placement(doc))
        for doc_id in list(node.docs):       # the ring may have moved documents away
            if name not in self.placement(doc_id):
                del node.docs[doc_id]
        return repaired

    def _repair(self, doc_ids) -> int:
        """Copy the newest live version to every live placement node that is behind."""
        repaired = 0
        for doc_id in doc_ids:
            live = [self.nodes[name] for name in self.placement(doc_id) if self.nodes[name].up]
            copies = [node.docs[doc_id] for node in live if doc_id in node.docs]
            if not copies:
                continue
            newest = max(copies, key=lambda entry: entry.version)
            for node in live:
                held = node.docs.get(doc_id)
                if held is None or held.version < newest.version:
                    node.docs[doc_id] = newest
                    repaired += 1
        return repaired

    def add_node(self, name: str) -> int:
        if not isinstance(name, str) or not name:
            raise ValueError("node name must be a non-empty string")
        if name in self.nodes:
            raise ValueError(f"node {name!r} already exists")
        self.nodes[name] = _Node(name)
        self._ring_add(name)
        return self._rebalance()

    def remove_node(self, name: str) -> int:
        node = self.nodes[name]              # KeyError for an unknown name
        if len(self.nodes) - 1 < self.replication:
            raise ValueError("too few nodes would remain for the replication factor")

        written = 0
        for doc_id, entry in list(node.docs.items()):   # hand the copies over first
            for other in self.placement(doc_id):
                if other == name or not self.nodes[other].up:
                    continue
                held = self.nodes[other].docs.get(doc_id)
                if held is None or held.version < entry.version:
                    self.nodes[other].docs[doc_id] = entry
                    written += 1

        del self.nodes[name]
        self._ring_remove(name)
        return written + self._rebalance()

    def _rebalance(self) -> int:
        """Give every live node exactly the documents its placement assigns to it."""
        written = 0
        for doc_id in self.written:
            placement = self.placement(doc_id)
            newest = None
            for node in self.nodes.values():        # newest copy held by any live node
                if not node.up:
                    continue
                entry = node.docs.get(doc_id)
                if entry is not None and (newest is None or entry.version > newest.version):
                    newest = entry
            if newest is None:
                continue
            for name in placement:
                node = self.nodes[name]
                if not node.up:
                    continue
                held = node.docs.get(doc_id)
                if held is None or held.version < newest.version:
                    node.docs[doc_id] = newest
                    written += 1
            for node in self.nodes.values():        # drop copies that are no longer owned
                if node.up and node.name not in placement and doc_id in node.docs:
                    del node.docs[doc_id]
        return written

    # --------------------------------------------------------------- status
    def live_nodes(self) -> list[str]:
        return sorted(name for name, node in self.nodes.items() if node.up)

    def copies(self) -> dict[str, list[str]]:
        return {name: sorted(node.docs) for name, node in self.nodes.items()}