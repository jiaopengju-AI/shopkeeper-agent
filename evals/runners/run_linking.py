"""
检索评测：词面（BM25） / 向量（本地 BGE + Qdrant 内存） / 混合（RRF）

三臂共用同一份"检索入口"（name/description/alias），只换打分方式，
所以比的是"召回策略"本身，而不是数据或索引差异。

指标：
- 列召回 Recall@5 / Recall@10、MRR：gold 只算业务列（join 键单独统计）
- 表召回 @3
- 指标召回 @3
- join 键召回率：说明"为什么主外键必须程序补齐"
- 取值召回 Recall@5：BM25 近似 ES

用法：.venv/Scripts/python.exe -m evals.runners.run_linking
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import jieba.analyse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.local_stack import (
    LexicalColumnRepository,
    TextEmbeddingAdapter,
    build_stack,
    dedupe_columns,
    rrf_fuse,
)
from evals.metrics.linking import mean, mrr, recall_at_k
from app.retrieval.normalize import expand_keywords

ROOT = Path(__file__).resolve().parents[2]
ALLOW_POS = ("n", "nr", "ns", "nt", "nz", "v", "vn", "a", "an", "eng", "i", "l")


def load_cases() -> list[dict]:
    path = ROOT / "evals" / "datasets" / "linking.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def table_ranking(columns: list[str]) -> list[str]:
    """按"列第一次出现"的顺序给表排序，而不是字典序——否则表召回@k 没有意义"""
    seen: list[str] = []
    for column_id in columns:
        table = column_id.split(".")[0]
        if table not in seen:
            seen.append(table)
    return seen


def keywords(query: str, limit: int = 16) -> list[str]:
    """与线上一致：jieba 词性过滤 + 原句兜底"""
    tags = jieba.analyse.extract_tags(query, allowPOS=ALLOW_POS)
    return sorted(set(tags + [query]))[:limit]


async def rank_lexical(query: str, stack) -> tuple[list[str], list[str]]:
    adapter = TextEmbeddingAdapter()
    column_repo = LexicalColumnRepository(stack.column_index)
    metric_repo = LexicalColumnRepository(stack.metric_index)
    columns, metrics = [], []
    for term in keywords(query):
        columns.extend(await column_repo.search(await adapter.aembed_query(term)))
        metrics.extend(await metric_repo.search(await adapter.aembed_query(term)))
    return [info.id for info in dedupe_columns(columns)], list(dict.fromkeys(m.id for m in metrics))


async def rank_dense(query: str, stack) -> tuple[list[str], list[str]]:
    columns, metrics = [], []
    for term in keywords(query):
        embedding = await stack.embedder.aembed_query(term)
        columns.extend(await stack.column_repo.search(embedding))
        metrics.extend(await stack.metric_repo.search(embedding))
    return [info.id for info in dedupe_columns(columns)], list(dict.fromkeys(m.id for m in metrics))


async def main() -> dict:
    cases = load_cases()
    stack = await build_stack(use_dense=True)

    rankings: dict[str, dict[str, list[str]]] = {}
    metrics_rank: dict[str, dict[str, list[str]]] = {}

    for case in cases:
        lex_columns, lex_metrics = await rank_lexical(case["query"], stack)
        dense_columns, dense_metrics = await rank_dense(case["query"], stack)
        rankings[case["id"]] = {
            "lexical": lex_columns,
            "dense": dense_columns,
            "hybrid": rrf_fuse(lex_columns, dense_columns),
        }
        metrics_rank[case["id"]] = {
            "lexical": lex_metrics,
            "dense": dense_metrics,
            "hybrid": rrf_fuse(lex_metrics, dense_metrics),
        }

    rows: dict[str, list[dict]] = {arm: [] for arm in ("lexical", "dense", "hybrid")}
    for case in cases:
        for arm in rows:
            columns = rankings[case["id"]][arm]
            metrics = metrics_rank[case["id"]][arm]
            rows[arm].append(
                {
                    "id": case["id"],
                    "query": case["query"],
                    "recall5": recall_at_k(columns, case["gold_columns"], 5),
                    "recall10": recall_at_k(columns, case["gold_columns"], 10),
                    "mrr": mrr(columns, case["gold_columns"]),
                    "table_recall3": recall_at_k(table_ranking(columns), case["gold_tables"], 3),
                    "metric_recall3": (
                        recall_at_k(metrics, case["gold_metrics"], 3) if case["gold_metrics"] else None
                    ),
                    "missing": [c for c in case["gold_columns"] if c not in columns[:10]],
                }
            )

    # join 键：gold 表上的所有主外键，看各臂能召回多少（预期很低 → 必须程序补齐）
    join_total = 0
    join_hits = {arm: 0 for arm in rows}
    for case in cases:
        keys = [
            column.id
            for table in case["gold_tables"]
            for column in stack.columns.values()
            if column.table_id == table and column.role in ("primary_key", "foreign_key")
        ]
        join_total += len(keys)
        for arm in rows:
            join_hits[arm] += sum(1 for key in keys if key in set(rankings[case["id"]][arm][:10]))

    # 取值召回：原词 vs 归一化（华北地区→华北、第一季度→Q1）
    value_total = 0
    value_stats = {"raw": 0, "normalized": 0}
    value_misses: list[dict] = []
    for case in cases:
        if not case["gold_values"]:
            continue
        raw_terms = keywords(case["query"])
        term_sets = {"raw": raw_terms, "normalized": expand_keywords(raw_terms)}
        retrieved = {}
        for arm_name, terms in term_sets.items():
            found: set[tuple[str, str]] = set()
            for term in terms:
                for value_info in await stack.value_repo.search(term):
                    found.add((value_info.column_id, value_info.value))
            retrieved[arm_name] = found
        for column_id, value in case["gold_values"]:
            value_total += 1
            for arm_name in value_stats:
                if (column_id, value) in retrieved[arm_name]:
                    value_stats[arm_name] += 1
            if (column_id, value) not in retrieved["normalized"]:
                value_misses.append({"id": case["id"], "want": f"{column_id}={value}"})

    summary = {}
    for arm, arm_rows in rows.items():
        summary[arm] = {
            "recall5": mean([r["recall5"] for r in arm_rows]),
            "recall10": mean([r["recall10"] for r in arm_rows]),
            "mrr": mean([r["mrr"] for r in arm_rows]),
            "table_recall3": mean([r["table_recall3"] for r in arm_rows]),
            "metric_recall3": mean([r["metric_recall3"] for r in arm_rows if r["metric_recall3"] is not None]),
            "join_key_recall": round(join_hits[arm] / join_total, 4) if join_total else 0.0,
        }

    result = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "n": len(cases),
        "arms": ["lexical(BM25)", "dense(BGE small onnx + Qdrant memory)", "hybrid(RRF)"],
        "summary": summary,
        "value_recall": {
            arm: round(hits / value_total, 4) if value_total else 0.0
            for arm, hits in value_stats.items()
        },
        "value_total": value_total,
        "value_misses": value_misses,
        "per_case": rows,
    }

    out = ROOT / "evals" / "results" / f"linking_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# 检索评测（schema linking）",
        "",
        f"- 数据：{len(cases)} 条问句（easy 5 / medium 15 / hard 6）",
        "- 索引：字段/指标按 name + description + alias 建入口（与线上构建逻辑同一份代码）",
        "- 三臂：词面 BM25 / 向量 BGE-small-zh(ONNX) + Qdrant 内存模式 / RRF 混合",
        "- 口径：gold 只统计业务列，join 键单独统计；取值召回用 BM25 近似 ES",
        "",
        "| 臂 | Recall@5 | Recall@10 | MRR | 表召回@3 | 指标召回@3 | join 键召回 |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm, row in summary.items():
        lines.append(
            f"| {arm} | {row['recall5']:.4f} | {row['recall10']:.4f} | {row['mrr']:.4f} | "
            f"{row['table_recall3']:.4f} | {row['metric_recall3']:.4f} | {row['join_key_recall']:.4f} |"
        )
    lines += [
        "",
        f"取值召回（原词）：{result['value_recall']['raw']:.4f}　"
        f"取值召回（归一化）：{result['value_recall']['normalized']:.4f}　共 {value_total} 条",
        "",
        "## 失败案例（混合臂前 10 名未覆盖）",
        "",
    ]
    misses = [r for r in rows["hybrid"] if r["missing"]]
    lines += [f"- {r['id']}「{r['query']}」缺：{', '.join(r['missing'])}" for r in misses] or ["- 无"]
    (ROOT / "evals" / "reports" / "linking.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({"summary": summary, "value_recall": result["value_recall"], "out": str(out)}, ensure_ascii=True, indent=2))
    return result


if __name__ == "__main__":
    asyncio.run(main())
