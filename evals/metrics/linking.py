"""检索类指标：Recall@k / MRR / Precision@k"""

from __future__ import annotations


def recall_at_k(ranked: list[str], gold: list[str], k: int) -> float:
    if not gold:
        return 0.0
    top = set(ranked[:k])
    return sum(1 for item in gold if item in top) / len(gold)


def precision_at_k(ranked: list[str], gold: list[str], k: int) -> float:
    if not ranked:
        return 0.0
    top = ranked[:k]
    return sum(1 for item in top if item in set(gold)) / len(top)


def mrr(ranked: list[str], gold: list[str]) -> float:
    gold_set = set(gold)
    for index, item in enumerate(ranked, start=1):
        if item in gold_set:
            return 1.0 / index
    return 0.0


def first_hit_rank(ranked: list[str], gold: list[str]) -> int | None:
    gold_set = set(gold)
    for index, item in enumerate(ranked, start=1):
        if item in gold_set:
            return index
    return None


def mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0
