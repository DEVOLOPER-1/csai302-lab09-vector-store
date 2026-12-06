"""Evaluate the five questions, the evidence gates and two ablations."""

from __future__ import annotations

import json
from pathlib import Path

from main import ask, build_pipeline


def load_questions(path="questions.json") -> list[dict]:
    return json.loads(Path(path).read_text())


def judge(entry: dict, answer, k: int) -> dict:
    sources = [hit.chunk.source for hit in answer.hits]
    retrieved = [wanted for wanted in entry["expected_sources"]
                 if any(wanted in source for source in sources)]
    text = answer.text.lower()
    keywords = [word for word in entry.get("expected_keywords", []) if word.lower() in text]

    if entry["expect"] == "answer":
        correct = answer.passed and bool(retrieved) and len(keywords) == len(entry["expected_keywords"])
    elif entry["expect"] == "abstain":
        correct = not answer.passed
    else:                                       # a false premise the corpus should rebut
        marker = entry.get("must_contain")
        correct = (not answer.passed) or (marker is not None and marker in text)

    return {
        "id": entry["id"],
        "question": entry["question"],
        "expect": entry["expect"],
        "decision": "answered" if answer.passed else "abstained",
        "k": k,
        "top_source": sources[0] if sources else None,
        "top_score": round(answer.hits[0].score, 3) if answer.hits else None,
        "expected_sources_retrieved": retrieved,
        "keywords_present": keywords,
        "answer": answer.text,
        "correct": bool(correct),
    }


def main() -> None:
    entries = load_questions()
    pipeline = build_pipeline(method="hnsw")
    results = [judge(entry, ask(entry["question"], pipeline, k=5), 5) for entry in entries]

    print(f"{'id':<18}{'expect':<9}{'decision':<11}{'top source':<22}{'score':>6}{'ok':>5}")
    for row in results:
        score = "-" if row["top_score"] is None else f"{row['top_score']:.3f}"
        print(f"{row['id']:<18}{row['expect']:<9}{row['decision']:<11}"
              f"{str(row['top_source']):<22}{score:>6}{'yes' if row['correct'] else 'no':>5}")
    answered = sum(1 for row in results if row["correct"])
    print(f"\n{answered} of {len(results)} cases matched their expectation")

    k_ablation = [judge(entries[0], ask(entries[0]["question"], pipeline, k=k), k) for k in (2, 5)]
    print("\nAblation 1, retrieved chunks (k):")
    for row in k_ablation:
        print(f"  k={row['k']}: top-1 {row['top_source']} score {row['top_score']} "
              f"decision {row['decision']} keywords {row['keywords_present']}")

    chunk_ablation = []
    for chunk_size, overlap in ((100, 20), (200, 40)):
        other = build_pipeline(chunk_size=chunk_size, overlap=overlap, method="exact")
        row = judge(entries[0], ask(entries[0]["question"], other, k=5, method="exact"), 5)
        row["chunk_size"], row["overlap"] = chunk_size, overlap
        chunk_ablation.append(row)
    print("\nAblation 2, chunk size and overlap:")
    for row in chunk_ablation:
        print(f"  {row['chunk_size']}/{row['overlap']}: top-1 {row['top_source']} "
              f"score {row['top_score']} decision {row['decision']}")

    payload = {"cases": results, "k_ablation": k_ablation, "chunk_ablation": chunk_ablation}
    Path("results").mkdir(exist_ok=True)
    Path("results/rag_eval.json").write_text(json.dumps(payload, indent=2) + "\n")
    print("\nsaved results/rag_eval.json")


if __name__ == "__main__":
    main()
