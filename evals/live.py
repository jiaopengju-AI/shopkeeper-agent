"""Run Shopkeeper graph checks with a live OpenAI-compatible model."""

import argparse
import asyncio
import os
from contextlib import ExitStack
from importlib import import_module
from math import isclose
from pathlib import Path
from unittest.mock import patch

from dotenv import load_dotenv

CASES = {
    "join": (
        "统计华北地区的销售总额，仅返回总额。",
        "SELECT SUM(order_amount) FROM fact_order JOIN dim_region USING(region_id) "
        "WHERE region_name='华北'",
    ),
    "filter": (
        "黄金会员有多少人？仅返回人数。",
        "SELECT COUNT(*) FROM dim_customer WHERE member_level='黄金'",
    ),
    "clarify": ("统计高价值客户人数。", None),
    "missing": ("请计算订单退款率。", None),
}


async def check(name, stack):
    from app.agent.graph import graph
    from app.agent.state import DataAgentState

    query, reference = CASES[name]
    outcomes = []
    async for event in graph.astream(
        input=DataAgentState(query=query), context=stack.context(), stream_mode="custom"
    ):
        if event["type"] != "progress":
            outcomes.append(event)
    if len(outcomes) != 1:
        return False
    event = outcomes[0]
    if reference is None:
        expected = "clarify" if name == "clarify" else "unanswerable"
        return event["type"] == expected and bool(event.get("message", "").strip())
    rows = event.get("data", [])
    if event["type"] != "result" or len(rows) != 1 or len(rows[0]) != 1:
        return False
    expected = stack.conn.execute(reference).fetchone()[0]
    return isclose(float(next(iter(rows[0].values()))), expected, abs_tol=0.01)


async def run(selected):
    from langchain_openai import ChatOpenAI

    from evals.local_stack import build_stack

    model = ChatOpenAI(
        model=os.environ["LLM_QWEN_MAX"], temperature=0, timeout=60, max_retries=0
    )
    stack = await build_stack(use_dense=True)
    failed = []
    try:
        with ExitStack() as bindings:
            bindings.enter_context(
                patch.dict(os.environ, SHOPKEEPER_ANSWERABILITY="checked")
            )
            for node in (
                "recall_column",
                "recall_value",
                "recall_metric",
                "filter_table",
                "filter_metric",
                "answerability",
                "generate_sql",
                "correct_sql",
            ):
                module = import_module(f"app.agent.nodes.{node}")
                bindings.enter_context(patch.object(module, "llm", model))
            for name in CASES:
                if selected not in ("all", name):
                    continue
                try:
                    ok = await check(name, stack)
                except Exception as exc:
                    print(name, type(exc).__name__)
                    ok = False
                print(name, "PASS" if ok else "FAIL")
                if not ok:
                    failed.append(name)
    finally:
        stack.conn.close()
        await stack.qdrant_client.close()
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[*CASES, "all"], default="all")
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "LLM_QWEN_MAX", "EVAL_BGE_MODEL"):
        if not os.getenv(key):
            parser.error(f"Missing {key}")
    return asyncio.run(run(args.case))


if __name__ == "__main__":
    raise SystemExit(main())
