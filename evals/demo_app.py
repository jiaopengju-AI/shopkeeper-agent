"""
现场演示用的最小服务

为什么单独写一个入口：
- 正式服务依赖 MySQL / Qdrant / ES / TEI（`docker compose up` 之后才有），面试现场不一定装得起来；
- 演示要的是"点开就有人看"，而不是"先装六个中间件"。

这个入口复用同一张 LangGraph 图、同一套节点、同一份 `conf/meta_config.yaml`，
只把外部依赖换成 `evals/local_stack.py` 的本地实现（SQLite + 内存 Qdrant + 本地 BGE），
所以演示的不是另一套代码。

两种模式：
- `--llm real`：真实模型端点（从环境变量或 deepsearch 的 .env 读取），可以问任意问题；
- `--llm fixture`：预置 6 个问题，固定输出，**不依赖网络**，用于兜底。

启动：
    .venv/Scripts/python.exe -m evals.demo_app --llm real --port 8010
    .venv/Scripts/python.exe -m evals.demo_app --llm fixture --port 8010
    .venv/Scripts/python.exe -m evals.demo_app --check          # 只做环境自检

页面：http://127.0.0.1:8010/
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("LLM_API_KEY", "demo-placeholder")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, StreamingResponse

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
from evals.local_stack import FakeChatModel, RealChatModel, build_stack, load_real_llm_env

NODES = {
    "recall_column": recall_column,
    "recall_value": recall_value,
    "recall_metric": recall_metric,
    "filter_table": filter_table,
    "filter_metric": filter_metric,
    "generate_sql": generate_sql,
    "correct_sql": correct_sql,
}

# 预置问题：每条都给"检索词 / 过滤结果 / 正确 SQL"，用于无网络时演示
FIXTURES = [
    {
        "id": "q1",
        "query": "统计华北地区的销售总额",
        "columns": ["销售额", "地区"],
        "values": ["华北"],
        "metrics": ["GMV"],
        "tables": {"fact_order": ["order_amount", "region_id"], "dim_region": ["region_name", "region_id"]},
        "sql": "SELECT r.region_name AS 地区, SUM(CAST(o.order_amount AS REAL)) AS 销售额 "
               "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
               "WHERE r.region_name = '华北' GROUP BY r.region_name",
    },
    {
        "id": "q2",
        "query": "华东地区的客单价是多少",
        "columns": ["客单价", "地区"],
        "values": ["华东"],
        "metrics": ["AOV"],
        "tables": {"fact_order": ["order_amount", "order_id", "region_id"], "dim_region": ["region_name", "region_id"]},
        "sql": "SELECT ROUND(SUM(CAST(o.order_amount AS REAL)) / COUNT(DISTINCT o.order_id), 2) AS 客单价 "
               "FROM fact_order o JOIN dim_region r ON o.region_id = r.region_id "
               "WHERE r.region_name = '华东'",
    },
    {
        "id": "q3",
        "query": "各品类的销量",
        "columns": ["品类", "销量"],
        "values": [],
        "metrics": [],
        "tables": {"fact_order": ["order_quantity", "product_id"], "dim_product": ["category", "product_id"]},
        "sql": "SELECT p.category AS 品类, SUM(CAST(o.order_quantity AS INTEGER)) AS 销量 "
               "FROM fact_order o JOIN dim_product p ON o.product_id = p.product_id "
               "GROUP BY p.category ORDER BY 销量 DESC",
    },
    {
        "id": "q4",
        "query": "黄金会员的消费总额",
        "columns": ["会员等级", "消费额"],
        "values": ["黄金"],
        "metrics": [],
        "tables": {"fact_order": ["order_amount", "customer_id"], "dim_customer": ["member_level", "customer_id"]},
        "sql": "SELECT c.member_level AS 会员等级, SUM(CAST(o.order_amount AS REAL)) AS 消费总额 "
               "FROM fact_order o JOIN dim_customer c ON o.customer_id = c.customer_id "
               "WHERE c.member_level = '黄金' GROUP BY c.member_level",
    },
    {
        "id": "q5",
        "query": "每个月的订单数",
        "columns": ["月份", "订单数"],
        "values": [],
        "metrics": [],
        "tables": {"fact_order": ["order_id", "date_id"], "dim_date": ["month", "date_id"]},
        "sql": "SELECT d.month AS 月份, COUNT(DISTINCT o.order_id) AS 订单数 "
               "FROM fact_order o JOIN dim_date d ON o.date_id = d.date_id "
               "GROUP BY d.month ORDER BY d.month",
    },
    {
        "id": "q6",
        "query": "销售额排名前三的品牌",
        "columns": ["品牌", "销售额"],
        "values": [],
        "metrics": ["GMV"],
        "tables": {"fact_order": ["order_amount", "product_id"], "dim_product": ["brand", "product_id"]},
        "sql": "SELECT p.brand AS 品牌, SUM(CAST(o.order_amount AS REAL)) AS 销售额 "
               "FROM fact_order o JOIN dim_product p ON o.product_id = p.product_id "
               "GROUP BY p.brand ORDER BY 销售额 DESC LIMIT 3",
    },
]


def match_fixture(query: str) -> dict | None:
    for case in FIXTURES:
        if case["query"] == query.strip():
            return case
    # 宽松匹配：包含关键词
    for case in FIXTURES:
        key = case["query"][:4]
        if key and key in query:
            return case
    return None


def build_models(mode: str):
    if mode == "real":
        env = load_real_llm_env()
        if not env:
            raise SystemExit("没有可用的模型配置（OPENAI_BASE_URL / OPENAI_API_KEY）")
        model = RealChatModel(env["model"], env["base_url"], env["api_key"], node="shared", retries=2)
        return {name: model for name in NODES}
    return {name: FakeChatModel(lambda _t: "", name) for name in NODES}


def make_responders(case: dict) -> dict:
    return {
        "recall_column": lambda _t: json.dumps(case["columns"], ensure_ascii=False),
        "recall_value": lambda _t: json.dumps(case["values"], ensure_ascii=False),
        "recall_metric": lambda _t: json.dumps(case["metrics"], ensure_ascii=False),
        "filter_table": lambda _t: json.dumps(case["tables"], ensure_ascii=False),
        "filter_metric": lambda _t: json.dumps(case["metrics"], ensure_ascii=False),
        "generate_sql": lambda _t: case["sql"],
        "correct_sql": lambda _t: case["sql"],
    }


class DemoState:
    def __init__(self) -> None:
        self.stack = None
        self.mode = "fixture"
        self.models: dict = {}
        self.lock = asyncio.Lock()
        self.original: dict = {name: mod.llm for name, mod in NODES.items()}
        self.ready = False

    async def setup(self, mode: str, model_dir) -> None:
        self.mode = mode
        self.stack = await build_stack(use_dense=True, model_dir=model_dir)
        self.models = build_models(mode)
        self.ready = True

    def health(self) -> dict:
        if not self.ready:
            return {"ready": False}
        return {
            "ready": True,
            "mode": self.mode,
            "tables": len(self.stack.config.tables or []),
            "columns": len(self.stack.columns),
            "metrics": len(self.stack.metrics),
            "orders": int(self.stack.conn.execute("select count(*) from fact_order").fetchone()[0]),
            "embedder": type(self.stack.embedder).__name__,
            "llm": self.mode,
            "presets": [c["query"] for c in FIXTURES],
        }


STATE = DemoState()
app = FastAPI(title="shopkeeper-agent demo")


@app.get("/api/health")
async def health():
    return STATE.health()


@app.post("/api/query")
async def query(payload: dict):
    text = (payload or {}).get("query", "").strip()
    if not text:
        return {"error": "query 不能为空"}

    async def stream():
        if not STATE.ready:
            yield "data: " + json.dumps({"type": "error", "message": "服务未就绪"}, ensure_ascii=False) + "\n\n"
            return

        case = match_fixture(text) if STATE.mode == "fixture" else None
        if STATE.mode == "fixture" and not case:
            message = "演示模式只覆盖预置问题；换真实模式（--llm real）可以问任意问题。"
            yield "data: " + json.dumps({"type": "error", "message": message}, ensure_ascii=False) + "\n\n"
            return

        async with STATE.lock:
            models = STATE.models
            if case:
                responders = make_responders(case)
                models = {name: FakeChatModel(responders[name], name) for name in NODES}
            try:
                for name, mod in NODES.items():
                    mod.llm = models[name]
                started = time.perf_counter()
                async for chunk in graph.astream(
                    input=DataAgentState(query=text), context=STATE.stack.context(), stream_mode="custom"
                ):
                    if isinstance(chunk, dict) and chunk.get("type") == "progress":
                        chunk = {**chunk, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}
                    yield "data: " + json.dumps(chunk, ensure_ascii=False, default=str) + "\n\n"
            except Exception as exc:
                yield "data: " + json.dumps(
                    {"type": "error", "message": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False
                ) + "\n\n"
            finally:
                for name, mod in NODES.items():
                    mod.llm = STATE.original[name]

    return StreamingResponse(stream(), media_type="text/event-stream")


PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>电商问数 · 演示</title>
<style>
:root{--ink:#1f2328;--muted:#6b7280;--line:#e5e7eb;--blue:#1a5fb4}
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei",sans-serif;color:var(--ink);background:#f6f7f9}
.wrap{max-width:960px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:20px;margin:0 0 4px}
.sub{color:var(--muted);font-size:13px;margin-bottom:18px}
.box{background:#fff;border:1px solid var(--line);border-radius:8px;padding:14px}
.row{display:flex;gap:8px}
input{flex:1;padding:10px 12px;border:1px solid var(--line);border-radius:6px;font-size:14px}
button{padding:10px 16px;border:0;border-radius:6px;background:var(--blue);color:#fff;font-size:14px;cursor:pointer}
button.ghost{background:#eef2f8;color:var(--blue)}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.chip{font-size:12px;padding:6px 10px;border:1px solid var(--line);border-radius:999px;background:#fff;cursor:pointer;color:#374151}
.steps{margin-top:16px}
.step{display:flex;justify-content:space-between;font-size:13px;padding:6px 2px;border-bottom:1px dashed var(--line)}
.step .s{color:var(--muted)}
.step.ok .s{color:#0f7b3e}
.step.err .s{color:#b42318}
pre{background:#0f172a;color:#e2e8f0;padding:12px;border-radius:8px;overflow:auto;font-size:12.5px;line-height:1.55}
table{width:100%;border-collapse:collapse;margin-top:10px;font-size:13px}
th,td{border:1px solid var(--line);padding:6px 8px;text-align:left}
th{background:#eef2f8}
.meta{font-size:12px;color:var(--muted);margin-top:8px}
h3{font-size:14px;margin:18px 0 6px}
</style></head><body><div class="wrap">
<h1>电商问数 Agent · 现场演示</h1>
<div class="sub" id="mode">加载中…</div>
<div class="box">
  <div class="row">
    <input id="q" placeholder="例如：统计华北地区的销售总额" />
    <button onclick="ask()">提问</button>
  </div>
  <div class="chips" id="chips"></div>
  <div class="steps" id="steps"></div>
</div>
<h3>生成的 SQL</h3>
<pre id="sql">（等待提问）</pre>
<h3>查询结果</h3>
<div class="box" id="result"><span class="meta">（等待提问）</span></div>
<div class="meta" id="timing"></div>
<script>
const steps=[];
function addStep(step,status){
  const i=steps.findIndex(x=>x.step===step);
  if(i>=0){steps[i].status=status}else{steps.push({step,status})}
  render();
}
function render(){
  document.getElementById('steps').innerHTML=steps.map(x=>{
    const ic=x.status==='success'?'ok':(x.status==='error'?'err':'');
    const label=x.status==='running'?'进行中':(x.status==='success'?'完成':'失败');
    return `<div class="step ${ic}"><span>${x.step}</span><span class="s">${label}</span></div>`
  }).join('');
}
async function ask(){
  const q=document.getElementById('q').value.trim(); if(!q) return;
  steps.length=0; render();
  document.getElementById('sql').textContent='（生成中…）';
  document.getElementById('result').innerHTML='<span class="meta">（等待结果）</span>';
  const t0=performance.now();
  const resp=await fetch('/api/query',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({query:q})});
  const reader=resp.body.getReader(); const dec=new TextDecoder(); let buf='';
  while(true){
    const {value,done}=await reader.read(); if(done) break;
    buf+=dec.decode(value,{stream:true});
    const parts=buf.split('\\n\\n'); buf=parts.pop()||'';
    for(const p of parts){
      const line=p.split('\\n').filter(l=>l.startsWith('data:')).map(l=>l.replace(/^data:\\s?/,'')).join('\\n');
      if(!line) continue;
      let ev; try{ev=JSON.parse(line)}catch(e){continue}
      if(ev.type==='progress'){ addStep(ev.step,ev.status); }
      else if(ev.type==='result'){ if(ev.sql){document.getElementById('sql').textContent=ev.sql} renderTable(ev.data); }
      else if(ev.type==='error'){ addStep('错误','error'); document.getElementById('result').innerHTML='<b style="color:#b42318">'+ev.message+'</b>'; }
    }
  }
  document.getElementById('timing').textContent='端到端 '+Math.round(performance.now()-t0)+' ms';
}
function renderTable(rows){
  if(!rows||!rows.length){document.getElementById('result').innerHTML='<span class="meta">（空结果）</span>';return}
  const cols=Object.keys(rows[0]);
  const head='<tr>'+cols.map(c=>`<th>${c}</th>`).join('')+'</tr>';
  const body=rows.map(r=>'<tr>'+cols.map(c=>`<td>${r[c]}</td>`).join('')+'</tr>').join('');
  document.getElementById('result').innerHTML='<table>'+head+body+'</table>';
}
fetch('/api/health').then(r=>r.json()).then(h=>{
  document.getElementById('mode').textContent =
    h.ready ? `模式：${h.mode}　${h.tables} 表 / ${h.columns} 列 / ${h.orders} 条订单　embedding：${h.embedder}` : '服务未就绪';
  document.getElementById('chips').innerHTML=(h.presets||[]).map(p=>`<span class="chip" onclick="document.getElementById('q').value='${p}';ask()">${p}</span>`).join('');
});
document.getElementById('q').addEventListener('keydown',e=>{if(e.key==='Enter')ask()});
</script></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return PAGE


def preflight(mode: str) -> int:
    ok = True
    print("== 环境自检 ==")
    print(f"python: {sys.version.split()[0]}")

    import importlib.util

    for name in ("fastapi", "qdrant_client", "onnxruntime", "tokenizers", "numpy", "sqlglot"):
        exists = importlib.util.find_spec(name) is not None
        ok = ok and exists
        print(f"  {'OK ' if exists else 'MISS'} {name}")

    from evals.local_stack import DEFAULT_BGE

    model_ok = (DEFAULT_BGE / "model.onnx").exists()
    ok = ok and model_ok
    print(f"  {'OK ' if model_ok else 'MISS'} 本地 BGE：{DEFAULT_BGE}")

    env = load_real_llm_env()
    print(f"  {'OK ' if env else 'MISS'} 模型配置：{(env or {}).get('model') or '未找到'}")
    if mode == "real" and not env:
        ok = False

    return 0 if ok else 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", choices=["real", "fixture"], default="fixture")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--model-dir", default=None)
    args = parser.parse_args()

    if args.check:
        raise SystemExit(preflight(args.llm))

    import uvicorn

    @app.on_event("startup")
    async def _startup():
        await STATE.setup(args.llm, Path(args.model_dir) if args.model_dir else None)
        print(f"[demo] ready mode={args.llm} -> http://{args.host}:{args.port}/")

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
