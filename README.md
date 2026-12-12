# NL2SQL Agent

> 电商数仓智能问数 · 元数据混合检索 · SQL 生成/校验/修正 · 只读守卫

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-NL2SQL-1C3C3C)
![License](https://img.shields.io/badge/License-MIT-green)

![电商问数首页](docs/images/shopkeeper-agent-home.jpg)

基于 [didilili/ai-agents-from-zero](https://github.com/didilili/ai-agents-from-zero) 实战项目与配套仓库 [shopkeeper-agent](https://github.com/didilili/shopkeeper-agent) 二次开发。原项目 MIT；本仓库的检索、SQL 安全、评测与文档改造由我完成。来源与许可见 [NOTICE](NOTICE)。

## 项目简介

面向电商数仓的自然语言问数 Agent：用户用自然语言提问，系统先召回相关字段、指标和字段取值，再组织上下文生成 SQL，经过校验、修正、执行后，以 SSE 流式返回分析结果。

它不是一个“模型直出 SQL”的 Demo，而是一条可拆解、可降级的工程链路：

```text
问题
  -> 关键词抽取
  -> 字段 / 指标 / 字段取值多路召回
  -> 候选表字段过滤、指标过滤、日期与数据库上下文补全
  -> SQL 生成
  -> 语法 / 只读 / 表白名单校验
  -> 失败修正（最多 N 轮）
  -> 执行
  -> SSE 返回进度、结果或错误
```

## 核心能力

- **元数据知识库**：表、字段、指标、字段取值分别落到 MySQL / Qdrant / Elasticsearch，支撑语义召回和值域检索。
- **混合检索**：字段/指标向量召回 + 字段取值全文检索 + 元数据过滤，而不是只做表级检索。
- **LangGraph 问数流程**：关键词抽取、多路召回、信息合并、SQL 生成、校验、修正、执行。
- **SQL 安全**：sqlglot AST 校验、只读、表白名单、自动 LIMIT、危险函数拦截。
- **流式接口**：FastAPI + SSE，返回节点进度、查询结果和错误。
- **评测**：检索三臂矩阵、SQL 闭环、编排/安全断言、上下文体积。
- **工程化**：FastAPI 生命周期、Repository 分层、request_id 日志、JSONL trace。

## 我的工作

| 能力 | 说明 | 入口 |
|---|---|---|
| 元数据检索入口 | 字段/指标/取值的召回入口与结果归一化，和具体存储解耦 | `app/retrieval/` |
| SQL 只读守卫 | 基于 sqlglot AST：只允许单条 `SELECT/UNION/CTE`、表白名单、自动补 `LIMIT`、拒绝危险函数 | `app/tools/sql_guard.py` |
| 校验-修正-执行闭环 | 改造 `validate_sql` / `correct_sql` / `run_sql`，把“修正后必须重新校验”和最大修正轮数写进流程 | `app/agent/nodes/` |
| 修复失败兜底 | 修正达到上限仍不通过时，不再执行 SQL，直接输出结构化错误 | `app/agent/nodes/fail_gracefully.py` |
| 请求级 trace | 每个请求一个 `run_id`，按天写 JSONL，记录节点、耗时、状态和产物规模 | `app/core/trace.py` |
| 评测 | 检索三臂矩阵、SQL 闭环、编排/安全断言、上下文体积 | `evals/` |
| 配置与仓储 | 新增 retrieval / sql / trace 配置段，适配 MySQL / ES / Qdrant repository 与 query_service | `conf/`、`app/repositories/`、`app/services/` |

## 架构

![系统架构](docs/images/shopkeeper-agent-system-architecture.svg)

```text
React + Vite
  -> FastAPI /api/query (SSE)
     -> LangGraph
        ├─ 关键词抽取
        ├─ 字段 / 指标 / 字段取值召回
        ├─ 候选过滤与上下文补全
        ├─ SQL 生成
        ├─ validate_sql (sqlglot + 表白名单 + LIMIT)
        ├─ correct_sql (最多 N 轮)
        ├─ run_sql
        └─ fail_gracefully (修正失败兜底)
     -> MySQL (meta / dw)
     -> Qdrant (字段、指标向量)
     -> Elasticsearch (字段取值全文索引)
     -> LLM
     -> JSONL trace
```

## 快速开始

环境：Python `>= 3.14`、[uv](https://docs.astral.sh/uv/)、Docker + Docker Compose、Node.js + `pnpm`。

```bash
# 1. 后端依赖
uv sync

# 2. 配置模型 API Key
cp .env.example .env
# 编辑 .env，填入 LLM_API_KEY

# 3. 下载 Embedding 模型（体积较大，不提交仓库）
uv run hf download BAAI/bge-large-zh-v1.5 \
  --local-dir docker/embedding/bge-large-zh-v1.5

# 4. 准备 ES 中文分词插件（不随仓库提交，约 4.5MB）
#    下载 elasticsearch-analysis-ik-8.19.10.zip 放到 docker/elasticsearch/plugins/

# 5. 启动 MySQL / Elasticsearch / Qdrant / Embedding
docker compose -f docker/docker-compose.yaml up -d

# 6. 构建元数据知识库
uv run python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml

# 7. 启动后端
uv run fastapi dev main.py
```

接口：

```text
POST http://127.0.0.1:8000/api/query
```

请求示例：

```json
{
  "query": "统计华北地区的销售总额"
}
```

SSE 消息类型：

| 类型 | 含义 |
|---|---|
| `progress` | 节点执行进度 |
| `result` | 最终查询结果 |
| `error` | 错误消息 |

启动前端：

```bash
cd frontend
pnpm install
pnpm dev
```

前端默认通过 Vite 代理把 `/api` 转发到 `http://127.0.0.1:8000`；需要修改时复制 `frontend/.env.example` 为 `frontend/.env`，设置 `VITE_DEV_PROXY_TARGET`。

## 评测

### 扩充评测结果

使用同一批 **120 个业务问题**评估字段链接、取值、提示上下文和 SQL 编排。

| 套件 | 对照结果 |
| --- | --- |
| 字段链接 | 前十候选找齐必要字段的题数为 **BM25 54/120、BGE 22/120、RRF 混合 59/120**。|
| 取值召回 | 60 道含枚举筛选值的题，归一化后整题条件找齐从 **30/60 提升到 52/60**。|
| 提示上下文 | RRF 筛选并补齐关联键后，提示词平均从 **6,421 字符降至 3,856 字符**（约减少 40%），字段与关联键均齐备的有 **63/120**。|
| SQL 编排 | **120/120** 条参考 SQL 经模拟模型回放，在本地 SQLite 得到预期结果。真实模型独立生成 SQL 的正确率待测。|
| 回归 | 原有 **24/24** 项检查通过。|

[完整对照表与复现命令](evals/expanded/README.md)

### 基础评测命令

评测走本地栈：`docker/mysql/dw.sql` 的种子数据灌进 SQLite，Qdrant 用内存模式，embedding 用本地 BGE（ONNX）。

```bash
# 可选评测依赖
uv pip install onnxruntime tokenizers numpy

# 1) 检索三臂矩阵：词面 BM25 / 向量 BGE / RRF 混合
uv run python -m evals.runners.run_linking

# 2) SQL 闭环：执行一致率 / 缺陷恢复 / 攻击拦截
uv run python -m evals.runners.run_sql

# 3) 编排与安全断言
uv run python -m evals.runners.run_smoke

# 4) 上下文体积
uv run python -m evals.runners.run_context_size
```

结果写入 `evals/results/*.json`（不提交），人读报告在 `evals/reports/*.md`。本地 BGE 目录可用 `EVAL_BGE_MODEL` 指定为含 `model.onnx` 的目录。

## 目录结构

```text
app/
  agent/        # LangGraph 图、状态、节点
  api/          # FastAPI 路由、依赖注入、生命周期
  clients/      # MySQL / Qdrant / ES / Embedding 客户端
  conf/         # 配置 dataclass 与加载
  core/         # 日志、request_id、trace
  entities/     # 业务数据对象
  models/       # SQLAlchemy ORM
  repositories/ # MySQL / Qdrant / ES 数据访问
  retrieval/    # 字段/指标/取值召回入口与归一化
  services/     # 元数据构建、问数查询
  tools/        # SQL Guard
conf/           # app_config.yaml、meta_config.yaml
docker/         # Compose、MySQL 初始化 SQL、ES 构建说明
evals/          # 数据集、runner、报告
frontend/       # React + Vite + Tailwind
prompts/        # SQL 生成、修正、过滤 Prompt
main.py         # FastAPI 入口
```

## 部署说明

- 完整链路依赖 Docker 中的 MySQL / Elasticsearch / Qdrant / Embedding 服务。
- ES 中文分词插件 IK 不随仓库提交，需按 `docker/elasticsearch/plugins/README.md` 手动放入。
- `docker/mysql/meta.sql` 和 `dw.sql` 会在 MySQL 容器首次启动时初始化元数据库和教学数仓。

## 来源与许可

- 上游教程：<https://github.com/didilili/ai-agents-from-zero>
- 上游项目：<https://github.com/didilili/shopkeeper-agent>
- 许可证：MIT；来源、版权与许可见 [NOTICE](NOTICE)。

## 数仓缺少数据时如何处理

[可回答性判断与评测结果](docs/practiq.md) 记录 SQL 格式修复、可选的三路决策、16 个缺数据轮次及完整开发集对照。默认关闭分类，设置 `SHOPKEEPER_ANSWERABILITY=checked` 可启用教学库依赖检查。复现步骤见 [评测集说明](evals/dataset_expansion/README.md)。
