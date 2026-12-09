"""抓取一次问数在 13 个节点上的真实输入/输出，用于写全链路走查文档。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("LLM_API_KEY", "capture")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.agent.graph import graph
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
from evals.local_stack import FakeChatModel, build_stack

NODES = {
    "recall_column": recall_column,
    "recall_value": recall_value,
    "recall_metric": recall_metric,
    "filter_table": filter_table,
    "filter_metric": filter_metric,
    "generate_sql": generate_sql,
    "correct_sql": correct_sql,
}

GOOD = (
    "SELECT r.region_name AS 地区, SUM(CAST(o.order_amount AS REAL)) AS 销售额 "
    "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
    "WHERE r.region_name = '华北' GROUP BY r.region_name"
)


def responders(case):
    return {
        "recall_column": lambda _t: json.dumps(case.get("columns", ["销售额", "地区"]), ensure_ascii=False),
        "recall_value": lambda _t: json.dumps(case.get("values", ["华北"]), ensure_ascii=False),
        "recall_metric": lambda _t: json.dumps(case.get("metrics", ["GMV"]), ensure_ascii=False),
        "filter_table": lambda _t: json.dumps(case.get("tables", {}), ensure_ascii=False),
        "filter_metric": lambda _t: json.dumps(case.get("metrics", ["GMV"]), ensure_ascii=False),
        "generate_sql": lambda _t: case.get("first", GOOD),
        "correct_sql": lambda _t: case.get("fixed", GOOD),
    }


def summarize(state: dict) -> dict:
    tables = state.get("table_infos") or []
    return {
        "keywords": state.get("keywords"),
        "columns": len(state.get("retrieved_column_infos") or []),
        "column_ids": [c.id for c in (state.get("retrieved_column_infos") or [])],
        "values": [v.value for v in (state.get("retrieved_value_infos") or [])],
        "metrics": [m.name for m in (state.get("retrieved_metric_infos") or [])],
        "tables": [t["name"] for t in tables],
        "table_columns": {t["name"]: [c["name"] for c in t["columns"]] for t in tables},
        "examples": {
            t["name"]: {c["name"]: c.get("examples") for c in t["columns"] if c["name"] in ("region_name", "province")}
            for t in tables
        },
        "sql": state.get("sql"),
        "error": state.get("error"),
        "repair_count": state.get("repair_count"),
        "date": state.get("date_info"),
        "db": state.get("db_info"),
    }


async def run(case: dict, stack) -> dict:
    fakes = {name: FakeChatModel(responders(case)[name], name) for name in NODES}
    original = {name: mod.llm for name, mod in NODES.items()}
    events, snaps = [], []
    started = time.perf_counter()
    try:
        for name, mod in NODES.items():
            mod.llm = fakes[name]
        async for mode, chunk in graph.astream(
            input=DataAgentState(query=case["query"]),
            context=stack.context(),
            stream_mode=["custom", "values"],
        ):
            if mode == "custom":
                events.append({**chunk, "t": round((time.perf_counter() - started) * 1000, 1)})
            else:
                snaps.append(summarize(chunk))
    finally:
        for name, mod in NODES.items():
            mod.llm = original[name]

    return {
        "query": case["query"],
        "events": events,
        "snapshots": snaps,
        "prompt_chars": {n: (m.calls[0]["prompt_chars"] if m.calls else 0) for n, m in fakes.items()},
        "rows": [e.get("data") for e in events if e.get("type") == "result"],
        "sql": [e.get("sql") for e in events if e.get("type") == "result"],
        "errors": [e.get("message") for e in events if e.get("type") == "error"],
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        "executed": [x["sql"] for x in stack.dw.executed],
        "validated": [(x["sql"], x["ok"], x["error"]) for x in stack.dw.validated],
    }


async def main() -> None:
    stack = await build_stack(use_dense=True)
    cases = {
        "main": {
            "query": "统计华北地区的销售总额",
            "columns": ["销售额", "地区"],
            "values": ["华北"],
            "metrics": ["GMV"],
            "tables": {"fact_order": ["order_amount", "region_id"], "dim_region": ["region_name", "region_id"]},
            "first": GOOD,
        },
        "repair": {
            "query": "统计华北地区的销售总额",
            "columns": ["销售额", "地区"],
            "values": ["华北"],
            "metrics": ["GMV"],
            "tables": {"fact_order": ["order_amount", "region_id"], "dim_region": ["region_name", "region_id"]},
            "first": GOOD.replace("o.order_amount", "o.amount"),
            "fixed": GOOD,
        },
        "fail": {
            "query": "统计华北地区的销售总额",
            "columns": ["销售额"],
            "values": ["华北"],
            "metrics": ["GMV"],
            "tables": {"fact_order": ["order_amount"], "dim_region": ["region_name"]},
            "first": "SELECT * FROM fact_order WHERE amount = ",
            "fixed": "SELECT * FROM fact_order WHERE amount = ",
        },
        "aov": {
            "query": "华东地区的客单价是多少",
            "columns": ["客单价", "地区"],
            "values": ["华东"],
            "metrics": ["AOV"],
            "tables": {"fact_order": ["order_amount", "order_id", "region_id"], "dim_region": ["region_name", "region_id"]},
            "first": "SELECT ROUND(SUM(CAST(o.order_amount AS REAL)) / COUNT(DISTINCT o.order_id), 2) AS 客单价 "
                     "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id WHERE r.region_name = '华东'",
        },
    }
    out = {}
    for name, case in cases.items():
        stack.dw.executed.clear()
        stack.dw.validated.clear()
        out[name] = await run(case, stack)
        print(name, "done", out[name]["elapsed_ms"], "ms", "rows", out[name]["rows"], "errors", out[name]["errors"][:1])

    out_path = ROOT / "evals" / "results" / "walkthrough.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(f"saved {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
