"""
本地评测栈

目标：不依赖 Docker / 外部服务，把「检索 → 上下文 → 生成 → 校验 → 执行」整条链路跑在本地，
并且尽量复用线上代码，而不是另写一套模拟。

组成：
- 数仓：docker/mysql/dw.sql 的种子数据灌进 SQLite（真实数据，真实执行）
- 元数据：conf/meta_config.yaml（真实配置）
- 向量库：Qdrant 内存模式 + 真实 ColumnQdrantRepository / MetricQdrantRepository
- Embedding：本地 BGE（ONNX），CLS pooling + L2 归一化
- 取值检索：BM25 代替 ES（标签里写明是替代实现）
- 大模型：夹具（固定输出）或真实模型，两种都被包成 LCEL Runnable

口径提醒：凡是"替代实现"的地方，报告里必须标注，不能当成线上效果。
"""

from __future__ import annotations

import ast
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import jieba
import numpy as np
import yaml
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable
from omegaconf import OmegaConf

# 配置里的 api_key 走 \，离线评测时没有真实 key，先给个占位
os.environ.setdefault("LLM_API_KEY", "local-eval")

from app.agent.context import DataAgentContext
from app.conf.meta_config import MetaConfig
from app.entities.column_info import ColumnInfo
from app.entities.metric_info import MetricInfo
from app.entities.table_info import TableInfo
from app.entities.value_info import ValueInfo
from app.repositories.qdrant.column_qdrant_repository import ColumnQdrantRepository
from app.repositories.qdrant.metric_qdrant_repository import MetricQdrantRepository
from app.retrieval.entries import IndexEntry, build_column_entries, build_metric_entries

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BGE = Path(
    os.getenv(
        "EVAL_BGE_MODEL",
        r"E:\jpj_project\deepsearch-agents\data\models\bge-small-zh-v1.5",
    )
)
INSERT_RE = re.compile(r"INSERT INTO (\w+)\s*\(([^)]*)\)\s*VALUES\s*(.*?);", re.S)
TUPLE_RE = re.compile(r"\((?:[^()']|'(?:[^']|'')*')*\)")


# --------------------------------------------------------------------------
# 1. 数据与元数据
# --------------------------------------------------------------------------
def load_seed_tables(dw_sql: Path | None = None) -> dict[str, dict]:
    text = (dw_sql or ROOT / "docker" / "mysql" / "dw.sql").read_text(encoding="utf-8")
    tables: dict[str, dict] = {}
    for match in INSERT_RE.finditer(text):
        table, columns_raw, values_raw = match.groups()
        columns = [c.strip() for c in columns_raw.split(",")]
        rows = []
        for chunk in TUPLE_RE.findall(values_raw):
            try:
                rows.append(ast.literal_eval(chunk))
            except (ValueError, SyntaxError):
                continue
        entry = tables.setdefault(table, {"columns": columns, "rows": []})
        entry["rows"].extend(rows)
    return tables


def build_sqlite(tables: dict[str, dict]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    for table, payload in tables.items():
        columns = payload["columns"]
        conn.execute(f'CREATE TABLE "{table}" (' + ",".join(f'"{c}" TEXT' for c in columns) + ")")
        conn.executemany(
            f'INSERT INTO "{table}" VALUES (' + ",".join("?" * len(columns)) + ")",
            [tuple(str(v) for v in row) for row in payload["rows"]],
        )
    conn.commit()
    return conn


def load_meta_config(path: Path | None = None) -> MetaConfig:
    context = OmegaConf.load(path or ROOT / "conf" / "meta_config.yaml")
    return OmegaConf.to_object(OmegaConf.merge(OmegaConf.structured(MetaConfig), context))


def build_meta(config: MetaConfig, seed: dict[str, dict]):
    columns: dict[str, ColumnInfo] = {}
    tables: dict[str, TableInfo] = {}
    values: list[ValueInfo] = []

    for table in config.tables or []:
        tables[table.name] = TableInfo(
            id=table.name, name=table.name, role=table.role, description=table.description
        )
        seed_table = seed.get(table.name, {"columns": [], "rows": []})
        positions = {name: i for i, name in enumerate(seed_table["columns"])}
        for column in table.columns:
            distinct: list = []
            if column.name in positions:
                idx = positions[column.name]
                for row in seed_table["rows"]:
                    if idx < len(row) and row[idx] not in distinct:
                        distinct.append(row[idx])
            columns[f"{table.name}.{column.name}"] = ColumnInfo(
                id=f"{table.name}.{column.name}",
                name=column.name,
                type="varchar",
                role=column.role,
                examples=distinct[:10],
                description=column.description,
                alias=list(column.alias),
                table_id=table.name,
            )
            if column.sync:
                for value in distinct:
                    values.append(
                        ValueInfo(
                            id=f"{table.name}.{column.name}.{value}",
                            value=str(value),
                            column_id=f"{table.name}.{column.name}",
                        )
                    )

    metrics = {
        metric.name: MetricInfo(
            id=metric.name,
            name=metric.name,
            description=metric.description,
            relevant_columns=list(metric.relevant_columns),
            alias=list(metric.alias),
        )
        for metric in config.metrics or []
    }
    return columns, metrics, tables, values


# --------------------------------------------------------------------------
# 2. 本地 BGE（ONNX）
# --------------------------------------------------------------------------
class LocalBgeEmbedder:
    """bge-small-zh-v1.5 / ONNX 推理：CLS pooling + L2 归一化"""

    def __init__(self, model_dir: Path | None = None):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model_dir = Path(model_dir or DEFAULT_BGE)
        if not (model_dir / "model.onnx").exists():
            raise FileNotFoundError(
                f"找不到本地 BGE 模型：{model_dir}。设置 EVAL_BGE_MODEL 指向含 model.onnx 的目录。"
            )
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.session = ort.InferenceSession(
            str(model_dir / "model.onnx"), providers=["CPUExecutionProvider"]
        )
        self.input_names = {i.name for i in self.session.get_inputs()}

    def embed(self, texts: list[str]) -> list[list[float]]:
        encodings = self.tokenizer.encode_batch(texts)
        # 变长序列要手动 pad 到同一长度，否则堆不成矩阵
        max_len = max(len(e.ids) for e in encodings)
        pad_id = self.tokenizer.token_to_id("[PAD]") or 0
        ids = np.array(
            [e.ids + [pad_id] * (max_len - len(e.ids)) for e in encodings], dtype=np.int64
        )
        mask = np.array(
            [e.attention_mask + [0] * (max_len - len(e.attention_mask)) for e in encodings],
            dtype=np.int64,
        )
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.input_names:
            feed["token_type_ids"] = np.zeros_like(ids)
        hidden = self.session.run(None, feed)[0]
        # CLS pooling（bge 的约定）
        vectors = hidden[:, 0, :]
        vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors.tolist()

    async def aembed_query(self, text: str) -> list[float]:
        return self.embed([f"为这个句子生成表示以用于检索相关文章：{text}"])[0]

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed(list(texts))


# --------------------------------------------------------------------------
# 3. 词面检索（BM25）：作为对照臂，也给取值召回做替代实现
# --------------------------------------------------------------------------
class BM25Index:
    def __init__(self, entries: list[tuple[str, object]], k1: float = 1.5, b: float = 0.75):
        self.docs = []
        self.owners = []
        self.k1, self.b = k1, b
        self.df: dict[str, int] = {}
        for text, owner in entries:
            tokens = [t for t in jieba.lcut(text.lower()) if t.strip()]
            self.docs.append(tokens)
            self.owners.append(owner)
            for token in set(tokens):
                self.df[token] = self.df.get(token, 0) + 1
        self.n = max(len(self.docs), 1)
        self.avgdl = sum(len(d) for d in self.docs) / self.n or 1.0

    def search(self, query: str, limit: int = 20) -> list[tuple[object, float]]:
        q = [t for t in jieba.lcut(query.lower()) if t.strip()]
        scores: list[float] = []
        for doc in self.docs:
            score = 0.0
            length = len(doc) or 1
            for token in q:
                tf = doc.count(token)
                if not tf:
                    continue
                idf = np.log(1 + (self.n - self.df.get(token, 0) + 0.5) / (self.df.get(token, 0) + 0.5))
                score += idf * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self.avgdl))
            scores.append(score)
        best: dict[str, tuple[object, float]] = {}
        for owner, score in zip(self.owners, scores):
            key = getattr(owner, "id", id(owner))
            if score > 0 and (key not in best or score > best[key][1]):
                best[key] = (owner, score)
        return sorted(best.values(), key=lambda item: item[1], reverse=True)[:limit]


class LexicalColumnRepository:
    """词面召回臂：实现和 ColumnQdrantRepository 相同的方法签名"""

    def __init__(self, index: BM25Index):
        self.index = index
        self.calls = 0

    async def search(self, embedding, score_threshold=None, limit=None):
        self.calls += 1
        query = embedding[1] if isinstance(embedding, tuple) else str(embedding)
        return [owner for owner, _ in self.index.search(query, limit=limit or 20)]


class TextEmbeddingAdapter:
    """把查询文本塞进 embedding 位置，让词面仓储能拿到原始 query"""

    async def aembed_query(self, text: str):
        return ("query", text)

    async def aembed_documents(self, texts: list[str]):
        return [("query", text) for text in texts]


class Bm25ValueRepository:
    """取值召回臂：BM25 代替 ES（ES 会做 IK 分词 + BM25，这里用 jieba + BM25 近似）"""

    def __init__(self, values: list[ValueInfo]):
        self.values = values
        self.index = BM25Index([(v.value, v) for v in values])

    async def search(self, keyword: str, score_threshold=None, limit=None):
        return [owner for owner, _ in self.index.search(keyword, limit=limit or 20)]


# --------------------------------------------------------------------------
# 4. 仓储替身
# --------------------------------------------------------------------------
class OfflineMetaRepository:
    def __init__(self, columns: dict[str, ColumnInfo], tables: dict[str, TableInfo]):
        self.columns = columns
        self.tables = tables

    async def get_column_info_by_id(self, id: str):
        return self.columns.get(id)

    async def get_table_info_by_id(self, id: str):
        return self.tables.get(id)

    async def get_key_columns_by_table_id(self, table_id: str):
        return [
            column
            for column in self.columns.values()
            if column.table_id == table_id and column.role in ("primary_key", "foreign_key")
        ]


class OfflineDWRepository:
    """SQLite 承担 EXPLAIN 校验与真实执行；签名与 DWMySQLRepository 对齐"""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.validated: list[dict] = []
        self.executed: list[dict] = []

    async def get_db_info(self):
        return {"dialect": "sqlite", "version": "3.x (local eval)"}

    async def validate(self, sql: str):
        try:
            self.conn.execute("EXPLAIN " + sql)
            self.validated.append({"sql": sql, "ok": True, "error": None})
        except sqlite3.Error as exc:
            self.validated.append({"sql": sql, "ok": False, "error": str(exc)})
            raise RuntimeError(str(exc)) from exc

    async def run(self, sql: str, max_rows: int | None = None, timeout_ms: int | None = None):
        cursor = self.conn.execute(sql)
        columns = [desc[0] for desc in cursor.description]
        rows = [dict(zip(columns, row)) for row in cursor.fetchmany(max_rows or 1000)]
        self.executed.append({"sql": sql, "rows": len(rows)})
        return rows


# --------------------------------------------------------------------------
# 5. 大模型：夹具 / 真实
# --------------------------------------------------------------------------
class FakeChatModel(Runnable):
    def __init__(self, responder, node: str = ""):
        self.responder = responder
        self.node = node
        self.calls: list[dict] = []

    def invoke(self, input, config=None, **kwargs):  # noqa: A002
        text = input.to_string() if hasattr(input, "to_string") else str(input)
        output = self.responder(text)
        self.calls.append({"node": self.node, "prompt_chars": len(text)})
        return AIMessage(content=output)

    async def ainvoke(self, input, config=None, **kwargs):  # noqa: A002
        return self.invoke(input, config, **kwargs)


class RealChatModel(Runnable):
    """OpenAI 兼容接口（智谱 glm-4.5-flash），带重试；配额 429 时抛出明确异常"""

    def __init__(self, model: str, base_url: str, api_key: str, node: str = "", retries: int = 3):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.node = node
        self.retries = retries
        self.calls: list[dict] = []

    def invoke(self, input, config=None, **kwargs):  # noqa: A002
        text = input.to_string() if hasattr(input, "to_string") else str(input)
        payload = json.dumps(
            {"model": self.model, "messages": [{"role": "user", "content": text}], "temperature": 0}
        ).encode()
        last_error = None
        for attempt in range(self.retries):
            request = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=90) as response:
                    body = json.loads(response.read().decode())
                content = body["choices"][0]["message"]["content"]
                self.calls.append({"node": self.node, "prompt_chars": len(text), "usage": body.get("usage")})
                return AIMessage(content=content)
            except urllib.error.HTTPError as exc:
                last_error = f"HTTP {exc.code}: {exc.read().decode()[:120]}"
                time.sleep(3 * (attempt + 1))
            except Exception as exc:  # 网络抖动
                last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(2)
        raise RuntimeError(f"LLM 调用失败（{self.node}）：{last_error}")

    async def ainvoke(self, input, config=None, **kwargs):  # noqa: A002
        return self.invoke(input, config, **kwargs)


def load_real_llm_env() -> dict | None:
    """从 deepsearch 的 .env 里借模型配置（同一个网关），读不到返回 None"""
    env_path = Path(r"E:\jpj_project\deepsearch-agents\.env")
    if not env_path.exists():
        return None
    values = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    base = values.get("OPENAI_BASE_URL")
    key = values.get("OPENAI_API_KEY")
    model = values.get("LLM_QWEN_MAX", "glm-4.5-flash")
    if not base or not key:
        return None
    return {"base_url": base, "api_key": key, "model": model}


# --------------------------------------------------------------------------
# 6. 组装一条可跑的本地链路
# --------------------------------------------------------------------------
@dataclass
class Stack:
    config: MetaConfig
    columns: dict[str, ColumnInfo]
    metrics: dict[str, MetricInfo]
    tables: dict[str, TableInfo]
    values: list[ValueInfo]
    conn: sqlite3.Connection
    qdrant_client: object
    column_repo: object
    metric_repo: object
    value_repo: object
    meta_repo: object
    dw: object
    embedder: object
    column_index: BM25Index
    metric_index: BM25Index

    def context(self) -> DataAgentContext:
        return DataAgentContext(
            column_qdrant_repository=self.column_repo,
            embedding_client=self.embedder,
            metric_qdrant_repository=self.metric_repo,
            value_es_repository=self.value_repo,
            meta_mysql_repository=self.meta_repo,
            dw_mysql_repository=self.dw,
        )


async def build_stack(
    use_dense: bool = True,
    model_dir: Path | None = None,
) -> Stack:
    from qdrant_client import AsyncQdrantClient

    seed = load_seed_tables()
    conn = build_sqlite(seed)
    config = load_meta_config()
    columns, metrics, tables, values = build_meta(config, seed)

    client = AsyncQdrantClient(location=":memory:")
    column_repo = ColumnQdrantRepository(client)
    metric_repo = MetricQdrantRepository(client)

    embedder = LocalBgeEmbedder(model_dir) if use_dense else TextEmbeddingAdapter()
    # 集合维度按本地模型的输出维度建（bge-small 512 / bge-large 1024），
    # 线上 ensure_collection 读的是配置里的 embedding_size
    dim = len(embedder.embed(["维度探测"])[0]) if use_dense else 8
    from qdrant_client.models import Distance, VectorParams

    for name in (column_repo.collection_name, metric_repo.collection_name):
        await client.create_collection(
            collection_name=name, vectors_config=VectorParams(size=dim, distance=Distance.COSINE)
        )

    column_entries: list[IndexEntry] = build_column_entries(config)
    metric_entries: list[IndexEntry] = build_metric_entries(config)

    if use_dense:
        ids = [entry.point_id for entry in column_entries]
        payloads = [asdict(columns[entry.owner_id]) for entry in column_entries]
        embeddings = embedder.embed([f"为这个句子生成表示以用于检索相关文章：{e.text}" for e in column_entries])
        await column_repo.upsert(ids, embeddings, payloads)

        ids = [entry.point_id for entry in metric_entries]
        payloads = [asdict(metrics[entry.owner_id]) for entry in metric_entries]
        embeddings = embedder.embed([f"为这个句子生成表示以用于检索相关文章：{e.text}" for e in metric_entries])
        await metric_repo.upsert(ids, embeddings, payloads)

    column_index = BM25Index([(entry.text, columns[entry.owner_id]) for entry in column_entries])
    metric_index = BM25Index([(entry.text, metrics[entry.owner_id]) for entry in metric_entries])

    return Stack(
        config=config,
        columns=columns,
        metrics=metrics,
        tables=tables,
        values=values,
        conn=conn,
        qdrant_client=client,
        column_repo=column_repo,
        metric_repo=metric_repo,
        value_repo=Bm25ValueRepository(values),
        meta_repo=OfflineMetaRepository(columns, tables),
        dw=OfflineDWRepository(conn),
        embedder=embedder,
        column_index=column_index,
        metric_index=metric_index,
    )


def dedupe_columns(infos: list[ColumnInfo]) -> list[ColumnInfo]:
    seen: dict[str, ColumnInfo] = {}
    for info in infos:
        seen.setdefault(info.id, info)
    return list(seen.values())


def rrf_fuse(*rankings: list[str], k: int = 60) -> list[str]:
    """Reciprocal Rank Fusion：只依赖名次，不依赖各臂的分数量纲"""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda key: scores[key], reverse=True)
