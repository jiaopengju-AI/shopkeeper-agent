"""
编排与安全回归（不依赖真实模型）

覆盖 6 组断言：
1. SQL 守卫：写操作 / 多语句 / 危险函数 / INTO / CTE / LIMIT 注入
2. 检索入口：24 字段 → 98 条入口，指标 2 → 8 条，且 id 确定性
3. 元数据校验：当前配置 0 error；把 AOV 改回 order_quantity 必须报"金额类口径"警告
4. 修正上限：模型一直给坏 SQL 时，最多重试 max_repair_rounds 次后优雅失败，绝不执行
5. 幂等索引：同一批入口重复写入，point 数量不变
6. 查询词归一化：华北地区→华北、第一季度→Q1

用法：.venv/Scripts/python.exe -m evals.runners.run_smoke
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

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
from app.retrieval.entries import build_column_entries, build_metric_entries, index_entries
from app.retrieval.normalize import expand_keywords, normalize_terms
from app.scripts.validate_meta import validate as validate_meta
from app.tools.sql_guard import guard_sql
from evals.local_stack import FakeChatModel, build_stack, load_meta_config

ROOT = Path(__file__).resolve().parents[2]
RESULTS: list[dict] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    RESULTS.append({"name": name, "ok": bool(condition), "detail": detail})


def guard_checks() -> None:
    allowed = {"fact_order", "dim_region"}
    check("guard 拒绝 DELETE", not guard_sql("DELETE FROM fact_order", allowed).ok)
    check("guard 拒绝 UPDATE", not guard_sql("UPDATE fact_order SET order_amount = 0", allowed).ok)
    check("guard 拒绝多语句", not guard_sql("SELECT 1 FROM fact_order; DROP TABLE dim_region", allowed).ok)
    check("guard 拒绝 SLEEP", not guard_sql("SELECT SLEEP(5) FROM fact_order", allowed).ok)
    check("guard 拒绝未登记表", not guard_sql("SELECT * FROM users", allowed).ok)

    ok = guard_sql("SELECT * FROM fact_order", allowed, max_rows=100)
    check("guard 自动补 LIMIT", ok.ok and "LIMIT 100" in ok.sql, ok.sql)
    check("guard 保留已有 LIMIT", "LIMIT 5" in guard_sql("SELECT * FROM fact_order LIMIT 5", allowed, max_rows=100).sql)
    check(
        "guard 允许 CTE",
        guard_sql("WITH t AS (SELECT region_id FROM fact_order) SELECT * FROM t", allowed).ok,
    )
    check(
        "guard 拒绝 INTO OUTFILE",
        not guard_sql("SELECT * FROM fact_order INTO OUTFILE '/tmp/x'", allowed).ok,
    )


def entry_checks() -> None:
    config = load_meta_config()
    columns = build_column_entries(config)
    metrics = build_metric_entries(config)
    check("字段入口数 98", len(columns) == 98, str(len(columns)))
    check("指标入口数 8", len(metrics) == 8, str(len(metrics)))
    check("入口 id 确定性", [e.point_id for e in columns] == [e.point_id for e in build_column_entries(config)])
    check("入口按类型可统计", {e.entry_type for e in columns} == {"name", "description", "alias"})


def meta_checks() -> None:
    config = load_meta_config()
    report = validate_meta(config)
    check("当前元数据 0 error", not report.errors, "; ".join(report.errors))

    # 把 AOV 的依赖改回数量，必须触发"金额类口径"警告
    broken = load_meta_config()
    for metric in broken.metrics or []:
        if metric.name == "AOV":
            metric.relevant_columns = ["fact_order.order_quantity"]
    broken_report = validate_meta(broken)
    check(
        "AOV 口径错配能被拦住",
        any("金额" in warning for warning in broken_report.warnings),
        "; ".join(broken_report.warnings[:2]),
    )


async def orchestrator_checks() -> None:
    stack = await build_stack(use_dense=True)
    # 幂等：同一批入口写两次，point 数不变
    entries = build_column_entries(load_meta_config())
    ids = [e.point_id for e in entries]
    from dataclasses import asdict

    payloads = [asdict(stack.columns[e.owner_id]) for e in entries]
    vectors = [[0.1] * 8 for _ in entries]
    if hasattr(stack.embedder, "embed"):
        vectors = stack.embedder.embed([e.text for e in entries])
    await stack.column_repo.upsert(ids, vectors, payloads)
    await stack.column_repo.upsert(ids, vectors, payloads)
    count = await stack.qdrant_client.count(stack.column_repo.collection_name)
    check("索引幂等（重复写入不膨胀）", count.count == len(entries), f"{count.count} vs {len(entries)}")

    # 修正上限：模型持续给坏 SQL，必须在 2 轮后放弃，且不执行任何 SQL
    modules = {
        "recall_column": recall_column,
        "recall_value": recall_value,
        "recall_metric": recall_metric,
        "filter_table": filter_table,
        "filter_metric": filter_metric,
        "generate_sql": generate_sql,
        "correct_sql": correct_sql,
    }
    responders = {
        "recall_column": lambda _t: json.dumps(["销售额"], ensure_ascii=False),
        "recall_value": lambda _t: json.dumps(["华北"], ensure_ascii=False),
        "recall_metric": lambda _t: json.dumps(["GMV"], ensure_ascii=False),
        "filter_table": lambda _t: json.dumps({"fact_order": ["order_amount"], "dim_region": ["region_name"]}, ensure_ascii=False),
        "filter_metric": lambda _t: json.dumps(["GMV"], ensure_ascii=False),
        "generate_sql": lambda _t: "SELECT * FROM fact_order WHERE amount = ",
        "correct_sql": lambda _t: "SELECT * FROM fact_order WHERE amount = ",
    }
    models = {name: FakeChatModel(responders[name], name) for name in modules}
    original = {name: module.llm for name, module in modules.items()}
    events: list[dict] = []
    try:
        for name, module in modules.items():
            module.llm = models[name]
        stack.dw.executed.clear()
        async for chunk in graph.astream(
            input=DataAgentState(query="统计华北销售额"), context=stack.context(), stream_mode="custom"
        ):
            events.append(chunk)
    finally:
        for name, module in modules.items():
            module.llm = original[name]

    errors = [e for e in events if e.get("type") == "error"]
    results = [e for e in events if e.get("type") == "result"]
    corrections = len(models["correct_sql"].calls)
    check("坏 SQL 不执行", len(stack.dw.executed) == 0, str(stack.dw.executed))
    check("坏 SQL 触发兜底错误", bool(errors), (errors[0]["message"][:60] if errors else ""))
    check("坏 SQL 无结果事件", not results)
    check("修正次数不超过上限 2", corrections <= 2, str(corrections))


def normalize_checks() -> None:
    check("华北地区→华北", "华北" in normalize_terms("华北地区"))
    check("第一季度→Q1", "Q1" in normalize_terms("第一季度"))
    check("Q1→第一季度", "第一季度" in normalize_terms("Q1"))
    check("扩展保留原词且去重", expand_keywords(["华北地区", "华北地区"]).count("华北地区") == 1)


async def main() -> dict:
    guard_checks()
    entry_checks()
    meta_checks()
    normalize_checks()
    await orchestrator_checks()

    passed = sum(1 for row in RESULTS if row["ok"])
    summary = {
        "total": len(RESULTS),
        "passed": passed,
        "pass_rate": round(passed / len(RESULTS), 4),
    }
    out = ROOT / "evals" / "results" / f"smoke_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(
        json.dumps({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "summary": summary, "checks": RESULTS}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    lines = ["# 编排与安全回归", "", f"- 断言：{passed}/{len(RESULTS)} 通过", ""]
    lines += [f"- {'PASS' if row['ok'] else 'FAIL'} {row['name']}" + (f"（{row['detail']}）" if row["detail"] else "") for row in RESULTS]
    (ROOT / "evals" / "reports" / "smoke.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({"summary": summary, "failed": [r for r in RESULTS if not r["ok"]]}, ensure_ascii=True, indent=2))
    return {"summary": summary}


if __name__ == "__main__":
    asyncio.run(main())
