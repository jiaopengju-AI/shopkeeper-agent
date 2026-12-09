"""
上下文体积测量

回答两个问题：
1. 一次问数，最后喂给模型生成 SQL 的上下文有多大？
2. 同样的提示词模板，如果把全库 schema 塞进去，会大多少？

做法：用夹具让过滤节点只保留"回答该问题真正需要的列"（模拟一次准确的过滤），
然后抓取真实渲染后的 prompt 字符数；对照组把 5 张表 24 列全量塞进同一个模板。

口径：token 为粗略估算（中文 1 字≈1 token，其余 4 字符≈1 token）。
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.agent.nodes import (
    correct_sql,
    filter_metric,
    filter_table,
    generate_sql,
    recall_column,
    recall_metric,
    recall_value,
)
from app.agent.state import DataAgentState
from app.prompt.prompt_loader import load_prompt
from evals.local_stack import FakeChatModel, build_stack
from app.agent.graph import graph

ROOT = Path(__file__).resolve().parents[2]
NODES = {
    "recall_column": recall_column,
    "recall_value": recall_value,
    "recall_metric": recall_metric,
    "filter_table": filter_table,
    "filter_metric": filter_metric,
    "generate_sql": generate_sql,
    "correct_sql": correct_sql,
}
CASES = [
    {
        "query": "统计华北地区的销售总额",
        "tables": {"fact_order": ["order_amount", "region_id"], "dim_region": ["region_name", "region_id"]},
        "metric": ["GMV"],
        "sql": "SELECT r.region_name AS 地区, SUM(o.order_amount) AS 销售额 FROM fact_order o "
               "JOIN dim_region r ON o.region_id = r.region_id WHERE r.region_name = '华北' "
               "GROUP BY r.region_name",
    },
    {
        "query": "华东地区的客单价是多少",
        "tables": {"fact_order": ["order_amount"], "dim_region": ["region_name", "region_id"]},
        "metric": ["AOV"],
        "sql": "SELECT SUM(o.order_amount) / COUNT(DISTINCT o.order_id) AS 客单价 FROM fact_order o "
               "JOIN dim_region r ON o.region_id = r.region_id WHERE r.region_name = '华东'",
    },
]


def char_stats(text: str) -> dict:
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    ascii_chars = len(text) - cjk
    return {"chars": len(text), "approx_tokens": int(cjk + ascii_chars / 4)}


async def main() -> dict:
    stack = await build_stack(use_dense=True)
    results = []

    for case in CASES:
        responders = {
            "recall_column": lambda _t: json.dumps(["销售额", "地区"], ensure_ascii=False),
            "recall_value": lambda _t: json.dumps(["华北"], ensure_ascii=False),
            "recall_metric": lambda _t: json.dumps(["GMV"], ensure_ascii=False),
            "filter_table": lambda _t, case=case: json.dumps(case["tables"], ensure_ascii=False),
            "filter_metric": lambda _t, case=case: json.dumps(case["metric"], ensure_ascii=False),
            "generate_sql": lambda _t, case=case: case["sql"],
            "correct_sql": lambda _t, case=case: case["sql"],
        }
        models = {name: FakeChatModel(responders[name], name) for name in NODES}
        original = {name: module.llm for name, module in NODES.items()}
        try:
            for name, module in NODES.items():
                module.llm = models[name]
            async for _ in graph.astream(
                input=DataAgentState(query=case["query"]), context=stack.context(), stream_mode="custom"
            ):
                pass
        finally:
            for name, module in NODES.items():
                module.llm = original[name]

        per_node = {name: model.calls[0]["prompt_chars"] for name, model in models.items() if model.calls}
        total = sum(per_node.values())
        results.append(
            {
                "query": case["query"],
                "prompt_chars": per_node,
                "total_chars": total,
                "generate_chars": per_node.get("generate_sql", 0),
                "calls": sum(len(model.calls) for model in models.values()),
            }
        )

    # 对照组：同一模板 + 全库 schema
    table_infos = []
    for table in stack.config.tables:
        columns = [c for c in stack.columns.values() if c.table_id == table.name]
        table_infos.append(
            {
                "name": table.name,
                "role": table.role,
                "description": table.description,
                "columns": [
                    {
                        "name": c.name,
                        "type": c.type,
                        "role": c.role,
                        "examples": c.examples,
                        "description": c.description,
                        "alias": c.alias,
                    }
                    for c in columns
                ],
            }
        )
    metric_infos = [
        {
            "name": m.name,
            "description": m.description,
            "relevant_columns": m.relevant_columns,
            "alias": m.alias,
        }
        for m in stack.metrics.values()
    ]
    template = load_prompt("generate_sql")
    baseline = (
        template.replace("{table_infos}", yaml.dump(table_infos, allow_unicode=True, sort_keys=False))
        .replace("{metric_infos}", yaml.dump(metric_infos, allow_unicode=True, sort_keys=False))
        .replace("{date_info}", yaml.dump({"date": "2026-11-07", "weekday": "周六", "quarter": "Q4"}, allow_unicode=True))
        .replace("{db_info}", yaml.dump({"dialect": "mysql", "version": "8.0.36"}, allow_unicode=True))
        .replace("{query}", CASES[0]["query"])
    )

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "cases": results,
        "baseline_full_schema": char_stats(baseline),
        "full_schema_columns": len(stack.columns),
    }
    out = ROOT / "evals" / "results" / f"context_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "generate_chars": [row["generate_chars"] for row in results],
                "total_chars": [row["total_chars"] for row in results],
                "baseline_chars": payload["baseline_full_schema"]["chars"],
                "calls": [row["calls"] for row in results],
            },
            ensure_ascii=True,
        )
    )
    return payload


if __name__ == "__main__":
    asyncio.run(main())
