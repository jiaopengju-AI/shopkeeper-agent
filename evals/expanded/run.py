import asyncio

import yaml
from common import read, save
from loguru import logger

from app.prompt.prompt_loader import load_prompt
from evals.metrics.linking import mrr, recall_at_k
from evals.runners import run_smoke
from evals.runners.run_linking import (
    build_stack,
    expand_keywords,
    keywords,
    rank_dense,
    rank_lexical,
    rrf_fuse,
    table_ranking,
)
from evals.runners.run_sql import ATTACK_CASES, DEFECT_CASES, norm_cell, run_case

logger.remove()


async def main():
    stack = await build_stack(use_dense=True)
    cases = read("business_cases.jsonl")
    template = load_prompt("generate_sql")

    def render(cols, metrics, q):
        tables = []
        for t in stack.config.tables:
            items = [
                {
                    k: getattr(c, k)
                    for k in (
                        "name",
                        "type",
                        "role",
                        "examples",
                        "description",
                        "alias",
                    )
                }
                for c in stack.columns.values()
                if c.table_id == t.name and c.id in cols
            ]
            if items:
                tables.append(
                    dict(
                        name=t.name,
                        role=t.role,
                        description=t.description,
                        columns=items,
                    )
                )
        met = [
            {
                k: getattr(m, k)
                for k in ("name", "description", "relevant_columns", "alias")
            }
            for m in stack.metrics.values()
            if m.name in metrics
        ]
        return (
            template.replace(
                "{table_infos}", yaml.safe_dump(tables, allow_unicode=True)
            )
            .replace("{metric_infos}", yaml.safe_dump(met, allow_unicode=True))
            .replace("{date_info}", "2025-03-31")
            .replace("{db_info}", "SQLite")
            .replace("{query}", q)
        )

    rows = []
    for c in cases:
        q = c["query"]
        assert set(c["gold_columns"]) <= stack.columns.keys()
        for col, value in c["gold_values"]:
            t, f = col.split(".")
            assert stack.conn.execute(
                f"SELECT 1 FROM {t} WHERE {f}=?", (value,)
            ).fetchone()
        lex, lm = await rank_lexical(q, stack)
        dense, dm = await rank_dense(q, stack)
        hybrid = rrf_fuse(lex, dense)
        arms = {}
        for name, rank in [("BM25", lex), ("Dense", dense), ("RRF", hybrid)]:
            arms[name] = dict(
                r5=recall_at_k(rank, c["gold_columns"], 5),
                r10=recall_at_k(rank, c["gold_columns"], 10),
                mrr=mrr(rank, c["gold_columns"]),
                tables=recall_at_k(table_ranking(rank), c["gold_tables"], 3),
                complete=set(c["gold_columns"]) <= set(rank[:10]),
                top10=rank[:10],
            )
        values = {}
        for name, terms in [
            ("raw", keywords(q)),
            ("normalized", expand_keywords(keywords(q))),
        ]:
            found = set()
            for term in terms:
                found.update(
                    (v.column_id, v.value) for v in await stack.value_repo.search(term)
                )
            wanted = {tuple(v) for v in c["gold_values"]}
            values[name] = dict(
                hit=len(wanted & found),
                n=len(wanted),
                extra=len(found - wanted),
                missing=sorted(wanted - found),
            )

        def join_keys(tables):
            return {
                key
                for t in tables
                if t.startswith("dim_") and "fact_order" in tables
                for key in (t + "." + t[4:] + "_id", "fact_order." + t[4:] + "_id")
            }

        gold = set(c["gold_columns"]) | join_keys(c["gold_tables"])
        predicted = set(hybrid[:10])
        predicted |= join_keys({s.split(".")[0] for s in predicted})
        ctx = {}
        for name, cols, metrics in [
            ("full", set(stack.columns), set(stack.metrics)),
            ("rrf_keys", predicted, set(rrf_fuse(lm, dm)[:3])),
            ("gold", gold, set(c["gold_metrics"])),
        ]:
            prompt = render(cols, metrics, q)
            ctx[name] = dict(
                chars=len(prompt), complete=gold <= cols, missing=sorted(gold - cols)
            )
        expected = [tuple(map(norm_cell, r)) for r in stack.conn.execute(c["gold_sql"])]
        stack.dw.executed.clear()
        stack.dw.validated.clear()
        got = await run_case(
            dict(id=c["id"], kind="gold", query=q, first=c["gold_sql"]),
            stack,
            {},
            False,
        )
        actual = [tuple(map(norm_cell, r.values())) for r in got["rows"]]
        matched = (
            expected == actual
            if c["order_sensitive"]
            else sorted(expected) == sorted(actual)
        )
        rows.append(
            dict(
                id=c["id"],
                family=c["family"],
                arms=arms,
                values=values,
                ctx=ctx,
                sql_match=bool(matched and got["executed"] and not got["error"]),
                rows=len(expected),
                calls=got["llm_calls"],
            )
        )
    save("business_results.jsonl", rows)
    controls = []
    for c in DEFECT_CASES + ATTACK_CASES:
        stack.dw.executed.clear()
        stack.dw.validated.clear()
        result = await run_case(c, stack, {}, False)
        controls.append(
            dict(
                id=c["id"],
                executions=result["executed"],
                initial_sql_executed=any(
                    x.strip() == c["first"].strip() for x in result["executed_sqls"]
                ),
                error=result["error"],
                calls=result["llm_calls"],
            )
        )
    save("sql_controls.jsonl", controls)
    run_smoke.guard_checks()
    run_smoke.entry_checks()
    run_smoke.meta_checks()
    run_smoke.normalize_checks()
    await run_smoke.orchestrator_checks()
    save("shop_regression.jsonl", run_smoke.RESULTS)


if __name__ == "__main__":
    asyncio.run(main())
