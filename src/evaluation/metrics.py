from math import log2


def rank_metrics(ranked: list[str], grades: dict[str, int], k: int = 5) -> dict[str, float]:
    if k < 1:
        raise ValueError("k must be positive")
    relevant = {key for key, grade in grades.items() if grade > 0}
    if not relevant:
        raise ValueError("Ranking metrics require at least one relevant evidence unit")
    distinct = list(dict.fromkeys(ranked))
    top = distinct[:k]
    hits = len(relevant.intersection(top))
    reciprocal = next((1 / rank for rank, key in enumerate(distinct, 1) if key in relevant), 0.0)

    def dcg(values):
        return sum((2**value - 1) / log2(rank + 1) for rank, value in enumerate(values, 1))

    return {"precision": hits / k, "recall": hits / len(relevant), "mrr": reciprocal,
            "ndcg": dcg([grades.get(key, 0) for key in top]) /
                    dcg(sorted((grades[key] for key in relevant), reverse=True)[:k])}
