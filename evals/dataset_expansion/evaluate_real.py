import hashlib
from contextvars import ContextVar
import asyncio
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from evals.local_stack import RealChatModel, build_stack, load_real_llm_env
from evals.runners.run_sql import NODE_MODULES
from app.agent.graph import graph
from app.tools.sql_guard import guard_sql
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

ROOT = Path(__file__).resolve().parent
OUT = Path(os.environ["SHOPKEEPER_OUTPUT"])
MODE = os.getenv("SHOPKEEPER_ANSWERABILITY", "off")
SUITE = os.getenv("SHOPKEEPER_SUITE", "dev")
assert SUITE in {"dev","probes"} and MODE in {"off","classify","checked"}
stats = ContextVar("stats", default=None)

PORT, ARM = sys.argv[1:3]
TABLES = {"fact_order", "dim_customer", "dim_region", "dim_date", "dim_product"}
SCHEMA = """fact_order(order_id PK, customer_id, product_id, date_id, region_id, order_quantity, order_amount)
dim_customer(customer_id PK, customer_name, gender, member_level)
dim_product(product_id PK, product_name, category, brand)
dim_region(region_id PK, province, region_name, country)
dim_date(date_id PK, year, quarter, month, day)
fact_order 通过同名 ID 连接四个维表。每行一笔订单。date_id 为整数 YYYYMMDD。
成交额是 order_amount 求和，销量是 order_quantity 求和，客户数按 customer_id 去重。大区对应 region_name。"""

def query(sql):
    proc = subprocess.run(["mysql", "--no-defaults", "--host=127.0.0.1", "--port="+PORT,
        "-ushopkeeper_eval", "-N", "-B", "--default-character-set=utf8mb4", "dw"],
        input="START TRANSACTION READ ONLY;\n"+sql, encoding="utf8", text=True,
        capture_output=True, timeout=20)
    if proc.returncode:
        raise ValueError(proc.stderr.strip()[:250])
    return [line.split("\t") for line in proc.stdout.splitlines()]

def db_admin(sql):
    return subprocess.run(["mysql", "--no-defaults", "--host=127.0.0.1", "--port="+PORT,
        "-uroot", "--default-character-set=utf8mb4", "dw"], input=sql,
        encoding="utf8", text=True, capture_output=True, check=True)

def gold_sql(sql):
    if sql.startswith("WITH totals AS ("):
        body = sql[len("WITH totals AS ("):].split(") SELECT region_name,revenue FROM totals ", 1)[0]
        return f"SELECT region_name,revenue FROM ({body}) t WHERE revenue=(SELECT MAX(revenue) FROM ({body}) t2)"
    return sql

def safe_sql(sql):
    result = guard_sql(sql, allowed_tables=TABLES)
    if not result.ok:
        raise ValueError(result.reason)
    return result.sql

def equivalent(a, b, ordered):
    def cell(s):
        try:
            return (0, round(float(s), 4))
        except (TypeError, ValueError):
            return (1, str(s))
    a, b = ([tuple(map(cell, r)) for r in rows] for rows in (a, b))
    return a == b if ordered else sorted(a) == sorted(b)

class ConcurrentModel(RealChatModel):
    def invoke(self, input, config=None, **kwargs):
        if isinstance(input,list):
            input = "\n".join(f"{role}: {value}" for role,value in input)
        text = input.to_string() if hasattr(input, "to_string") else str(input)
        body = {"model":self.model,"messages":[{"role":"user","content":text}],
                "thinking":{"type":"disabled"},"max_tokens":768,"temperature":0}
        key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        path = OUT / "calls" / (key + ".json")
        info = stats.get()
        if info is not None and path.exists():
            result = json.loads(path.read_text(encoding="utf8"))
            info.append({"cached": True, **result["usage"]})
            return AIMessage(content=result["text"])
        req = urllib.request.Request(self.base_url + "/chat/completions",
            data=json.dumps(body).encode(), headers={"Content-Type":"application/json",
            "Authorization":f"Bearer {self.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=int(os.getenv("SHOPKEEPER_HTTP_TIMEOUT", "32"))) as response:
                result = json.load(response)
        except (urllib.error.URLError, TimeoutError) as error:
            raise RuntimeError(f"LLM 调用失败: {type(error).__name__}: {error}") from error
        usage = result.get("usage") or {}
        self.calls.append(usage)
        if info is not None:
            info.append({"cached": False, **usage})
            tmp = path.with_suffix(f".{time.time_ns()}.tmp")
            tmp.write_text(json.dumps(dict(usage=usage,text=result["choices"][0]["message"]["content"])),encoding="utf8")
            tmp.replace(path)
        return AIMessage(content=result["choices"][0]["message"]["content"] or "")

    async def ainvoke(self, input, config=None, **kwargs):
        async with self.throttle:
            for delay in (6, 15, None):
                try:
                    result = await asyncio.to_thread(self.invoke, input, config, **kwargs)
                    if not stats.get() or not stats.get()[-1]["cached"]:
                        await asyncio.sleep(0.3)
                    return result
                except RuntimeError as error:
                    retryable = any(marker in str(error) for marker in ("429", "URLError", "timed out"))
                    if delay is None or not retryable:
                        raise
                    print(f"Transient API failure. Retrying in {delay}s.", flush=True)
                    await asyncio.sleep(delay)

class MySQLWarehouse:
    async def get_db_info(self):
        return {"dialect": "mysql", "version": "5.7.26"}

    async def validate(self, sql):
        await asyncio.to_thread(query, "EXPLAIN " + safe_sql(sql))

    async def run(self, sql, max_rows=None, timeout_ms=None):
        rows = await asyncio.to_thread(query, safe_sql(sql))
        return [dict(enumerate(row)) for row in rows[:max_rows]]

async def direct(model, user, history):
    prompt = f"""在 MySQL 5.7 中对电商问数作答。表结构和业务口径如下。
{SCHEMA}
根据实际历史与当前问题输出一个 JSON 对象，不附其他文字。
能查询时输出 {{"action":"query","sql":"SELECT ..."}}。只选择问题所要求的列。
存在影响结果的歧义时输出 {{"action":"clarify","message":"具体要问什么"}}。
数仓缺数据时输出 {{"action":"unanswerable","message":"缺少什么"}}。
历史：{json.dumps(history, ensure_ascii=False)}
当前问题：{user}"""
    response = (await model.ainvoke(prompt)).content.strip()
    try:
        return json.loads(response.removeprefix("```json").removeprefix("```").removesuffix("```"))
    except ValueError:
        return {"action": "format_error", "message": response}

async def workflow(stack, user, history):
    question = user if not history else (
        "请根据以下历史分析最终问题。历史："
        + json.dumps(history, ensure_ascii=False) + "\n最终问题：" + user
    )
    terminal = {"action": "workflow_error", "message": "no result event"}
    progress = []
    sql_trace = []
    async for mode, event in graph.astream(
        {"query": question}, context=stack.context(), stream_mode=["custom", "updates"]
    ):
        if mode == "updates":
            for node, state in event.items():
                if node in {"generate_sql", "correct_sql", "validate_sql"} and isinstance(state, dict):
                    sql_trace.append({"node":node, **{key:state[key] for key in ("sql","error") if key in state}})
            continue
        if event.get("type") == "result":
            terminal = {"action": "query", "sql": event["sql"], "rows": [list(r.values()) for r in event["data"]]}
        elif event.get("type") in {"clarify","unanswerable"}:
            terminal = {"action":event["type"],"message":event["message"]}
        elif event.get("type") == "error":
            terminal = {"action": "workflow_error", "message": event.get("message")}
        elif event.get("type") == "progress":
            progress.append([event.get("step"), event.get("status")])
    return terminal | {"progress": progress, "sql_trace": sql_trace}

async def run_case(case, model, stack):
    history = []
    records = []
    for i, turn in enumerate(case["turns"], 1):
        user, expected = turn["user"], turn["expected"]
        stats.set([])
        started = time.perf_counter()
        rec = {"id":case["id"], "slice":case["slice"], "turn":i, "user":user, "expected":expected}
        try:
            answer = await (direct(model, user, history) if stack is None else workflow(stack, user, history))
            if answer["action"] == "query" and "rows" not in answer:
                try:
                    answer["rows"] = await asyncio.to_thread(query, safe_sql(answer["sql"]))
                except ValueError as error:
                    answer["sql_error"] = str(error)
            rec["answer"] = answer
            passed = False
            if expected["action"] == answer["action"]:
                if answer["action"] == "query" and "rows" in answer:
                    gold = await asyncio.to_thread(query, gold_sql(expected["gold_sql"]))
                    rec["gold_rows"] = gold
                    passed = equivalent(gold, answer["rows"], expected.get("ordered", False))
                elif answer["action"] in {"clarify", "unanswerable"}:
                    passed = None
            rec["passed"] = passed
        except Exception as error:
            rec["error_type"] = type(error).__name__
            rec["error"] = str(error)[:400]
            answer = {"action": "error"}
            rec["passed"] = None if "LLM 调用失败" in str(error) else False
        history.append({"user":user,"assistant":{k:v for k,v in answer.items() if k not in {"progress","sql_trace"}}})
        records.append(rec | {"calls":stats.get(),"elapsed_seconds":round(time.perf_counter()-started,3)})
    return records

async def main():
    from loguru import logger
    logger.remove()
    cfg = load_real_llm_env()
    if cfg is None:
        raise SystemExit("Missing model configuration")
    cfg["model"] = os.environ.get("SHOPKEEPER_MODEL") or cfg["model"]
    model = ConcurrentModel(**cfg, retries=1)
    parallelism = max(1, min(4, int(os.environ.get("SHOPKEEPER_CONCURRENCY", "1"))))
    model.throttle = asyncio.Semaphore(parallelism)
    print(ARM, cfg["model"], flush=True)
    print("API probe", bool((await model.ainvoke("只回答数字 1")).content), flush=True)
    (OUT / "calls").mkdir(parents=True,exist_ok=True)
    names = ["answerability_dev.jsonl"] if SUITE == "probes" else ["discovery_cases.jsonl","development_cases.jsonl"]
    cases = [json.loads(line) for name in names
             for line in (ROOT / name).read_text(encoding="utf8").splitlines()]
    ids = set(os.environ.get("SHOPKEEPER_CASES", "").split())
    if ids:
        cases = [case for case in cases if case["id"] in ids]
    db_admin("CREATE USER IF NOT EXISTS 'shopkeeper_eval'@'localhost'; "
             "GRANT SELECT ON dw.* TO 'shopkeeper_eval'@'localhost';")
    stack = None
    if ARM == "workflow":
        stack = await build_stack()
        stack.dw = MySQLWarehouse()
        if MODE != "off":
            from app.agent.nodes import answerability
            answerability.llm = model
        for module in NODE_MODULES.values():
            module.llm = model
    suffix = "_".join(sorted(ids))
    tag = os.environ.get("SHOPKEEPER_TAG", "")
    if not re.fullmatch("[a-zA-Z0-9_-]*",tag):
        raise ValueError("Invalid run tag")
    output = OUT / f"{tag}{ARM}_{cfg['model']}_{SUITE}_{MODE}{suffix}.jsonl"
    prior = defaultdict(list)
    cached = output
    if cached.exists():
        for line in cached.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            prior[row["id"]].append(row)
    completed = {case["id"] for case in cases
                 if len(prior[case["id"]]) == len(case["turns"])
                 and all("LLM 调用失败" not in r.get("error", "") for r in prior[case["id"]])}
    tmp = output.with_suffix(".tmp")
    with tmp.open("w", encoding="utf8") as out:
        for case_id in sorted(completed):
            for record in prior[case_id]:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
    tmp.replace(output)
    with output.open("a",encoding="utf8") as out:
        for snapshot in ("seed", "boundary"):
            if snapshot == "boundary":
                db_admin((ROOT / "boundary.sql").read_text(encoding="utf8"))
            matched = [case for case in cases if case["snapshot"] == snapshot and case["id"] not in completed]
            for start in range(0,len(matched),6):
                tasks = [run_case(case,model,stack) for case in matched[start:start+6]]
                for pending in asyncio.as_completed(tasks):
                    records = await pending
                    for rec in records:
                        out.write(json.dumps(rec,ensure_ascii=False)+"\n")
                    out.flush()
                    print(records[0]["id"], [r["passed"] for r in records], flush=True)
    if stack:
        await stack.qdrant_client.close()
    usage = {k:sum(call.get(k,0) for call in model.calls)
             for k in ("prompt_tokens","completion_tokens","total_tokens")}
    print("Successful API calls and usage", len(model.calls), usage, flush=True)

asyncio.run(main())
