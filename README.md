# Shopkeeper · 电商数仓智能问数

将自然语言转换为 SQL（NL2SQL），查询订单、商品和客户数据。系统检索字段与业务指标，生成并校验只读 SQL，通过流式接口返回查询进度与结果。可选的问数路由还能追问模糊条件，或说明数仓缺少哪些数据。

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-NL2SQL-1C3C3C)
![License](https://img.shields.io/badge/License-MIT-green)

[问数流程](#问数流程) · [评测结果](#评测结果) · [快速开始](#快速开始) · [本地验证](#本地验证) · [来源与许可](#来源与许可)

**本仓库的工程改造**覆盖元数据召回、SQL 校验与纠错、可回答性判断和分阶段评测。基于 [上游项目](https://github.com/didilili/shopkeeper-agent) 二次开发。

| 业务问题 | 技术改进 | 验证结果 |
| :-- | :-- | :-- |
| 用户说的地区、品类与库中写法不同 | 归一化后匹配字段与枚举值 | [整题筛选值找齐 **30/60 → 52/60**](evals/expanded/README.md) |
| 跨表统计容易漏掉连接字段 | BM25 与 BGE 召回后按排名融合 | [前十候选的必要关联键召回率 **57.2% → 75.6%**](evals/expanded/README.md) |
| 数仓缺少目标指标仍给出查询结果 | 可选分类与指标依赖校验 | [真实模型开发集的缺数据轮次中，错误返回结果的轮次 **7/10 → 1/10**](docs/practiq.md) |

![Shopkeeper 问数结果](docs/images/shopkeeper-agent-query-result.jpg)

<details>
<summary>查看问数首页与系统架构</summary>

![问数首页](docs/images/shopkeeper-agent-home.jpg)
![系统架构](docs/images/shopkeeper-agent-system-architecture.svg)

</details>

## 问数流程

```mermaid
flowchart TD
    A[用户问题] --> B[提取关键词]
    B --> C[字段与指标向量检索]
    B --> D[字段取值全文检索]
    C & D --> E[合并候选并补全日期与表结构]
    E --> F{可回答性判断}
    F -->|默认直通或可查询| G[生成 SQL]
    F -->|口径不清| H[追问并接收补充]
    F -->|缺少数据| I[说明缺失信息]
    G --> J{SQL 校验}
    J -->|通过| K[只读执行并返回结果]
    J -->|可重试| L[按错误信息修正]
    L --> J
    J -->|达到上限| M[返回结构化错误]
```

### 从一句话到跨表查询

> 统计华北地区的销售总额。

“华北”是地区表中的取值，订单金额在事实表中。系统需要找到金额字段、地区名称，以及两张表共有的 `region_id`。下面是依据 [教学库](docker/mysql/dw.sql) 编写的参考 SQL。

```sql
SELECT ROUND(SUM(o.order_amount), 2) AS total_sales
FROM fact_order AS o
JOIN dim_region AS r ON o.region_id = r.region_id
WHERE r.region_name = '华北'
LIMIT 1;
```

在仓库种子数据上，参考查询的销售总额为 **41,099.50 元**。可以用这个值检查生成的查询是否正确保留了地区条件。

- **召回与筛选** · [LangGraph](app/agent/graph.py) 并行召回字段、指标、取值。Qdrant 负责向量检索，Elasticsearch 查找实际取值，合并后筛选表和指标并补充数据库上下文。
- **校验与纠错** · [SQL 守卫](app/tools/sql_guard.py) 用 sqlglot 把 SQL 解析为语法树，检查单条只读查询、表白名单、危险函数与行数限制。修正后的 SQL 必须再次校验，超过修正上限后[返回错误](app/agent/nodes/fail_gracefully.py)。
- **执行与追踪** · 通过 SSE（服务器推送事件）传递节点进度和查询结果。[请求轨迹](app/core/trace.py) 按 `run_id` 记录节点耗时、状态与产物规模，便于定位召回、生成或执行环节的问题。

### 哪些问题应该先追问

“高价值客户有多少人”需要先确定高价值的定义。“退款率是多少”则需要退款事实，不能用负订单金额代替。参考 PRACTIQ 的分类与澄清任务，[路由节点](app/agent/nodes/answerability.py) 将输入分为查询、追问和暂无法回答三种动作。

| `SHOPKEEPER_ANSWERABILITY` | 行为 |
| :-- | :-- |
| `off`（默认） | 直接进入 SQL 生成，生成和修正出口均处理 Markdown 代码围栏 |
| `classify` | 增加一次模型判断，决定查询、追问或说明缺失信息 |
| `checked` | 在分类基础上，核对识别出的标准指标是否具备必要字段 |

前端把紧接着的补充输入与原问题、追问一起提交。依赖规则基于当前五张教学表，迁移数仓时需同步字段目录与指标映射。

## 评测结果

### 本地检索与上下文

[120 条业务问句](evals/expanded/README.md) 包含 60 条带枚举筛选的派生问句。逐阶段计分可以区分字段遗漏、值匹配和生成输入过长。

| 字段检索方式 | 前十候选的字段召回率 | 必要关联键召回率 | 找齐业务字段的题数 |
| :-- | --: | --: | --: |
| BM25 关键词 | 78.0% | 57.2% | 54/120 |
| BGE 向量 | 59.1% | 66.9% | 22/120 |
| RRF 排名融合 | **79.7%** | **75.6%** | **59/120** |

跨表汇总需要同时找到业务字段和连接两张表的键。与 BM25 相比，融合检索将必要关联键召回率提高了 **18.4 个百分点**。

### 筛选值与提示词

| 评测指标 | 原始方案 | 优化方案 | 变化 |
| :-- | --: | --: | --: |
| 字段与取值正确配对 · 归一化前后 | 48/80 | **72/80** | 多 24 对 |
| 整题筛选值找齐 · 归一化前后 | 30/60 | **52/60** | 多 22 题 |
| 平均提示字符数 · 全库与融合筛选补键 | 6,421 | **3,856** | 减少 40% |

60 道带筛选条件的问题共涉及 80 个字段与取值组合。每题所有条件都匹配才算找齐。提示长度按全部 120 题计算。[完整对照](evals/expanded/README.md) 同时记录字段覆盖与参考 SQL 回放结果。

### 真实模型与 MySQL

使用 GLM-4-Flash 和 MySQL 基础、边界两份数据快照，对比三种路由配置。下表选取 80 个开发场景中的歧义和缺数据轮次，箭头表示指标的改善方向。

| 专项指标 | 默认直通 | 独立分类 | 分类与字段校验 |
| :-- | --: | --: | --: |
| 追问切中歧义 ↑ | 0/8 | 2/8 | **2/8** |
| 正确说明数据缺失 ↑ | 0/10 | 1/10 | **3/10** |
| 缺数据却返回查询结果 ↓ | 7/10 | 1/10 | **1/10** |

后两行使用相同的 10 个轮次。部分请求转为追问，因此减少错误查询和正确说明缺失分别计分。

额外分类可能对明确问题发起多余追问，整体场景通过数未超过默认路径，因此将路由保留为可选功能。[完整对照与逐题复盘](docs/practiq.md) · [数据构建与评分](evals/dataset_expansion/README.md)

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

接口与请求示例

```text
POST http://127.0.0.1:8000/api/query
```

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
| `clarify` / `unanswerable` | 可选路由的追问或数据缺失说明 |
| `error` | 错误消息 |

启动前端：

```bash
cd frontend
pnpm install
pnpm dev
```

前端默认通过 Vite 代理把 `/api` 转发到 `http://127.0.0.1:8000`；需要修改时复制 `frontend/.env.example` 为 `frontend/.env`，设置 `VITE_DEV_PROXY_TARGET`。

[IK 插件安装说明](docker/elasticsearch/plugins/README.md) · [元数据配置](conf/meta_config.yaml) · [服务配置](conf/app_config.yaml)

## 本地验证

安装依赖后，从仓库根目录运行单元测试和专项数据检查：

```bash
uv run python -m unittest discover -s tests
uv run python evals/dataset_expansion/validate.py --probes
```

专项集共 24 个场景、28 轮，独立于 80 个开发场景。上述检查验证数据结构与测试断言。调用真实模型的步骤见 [MySQL 对照实验](evals/dataset_expansion/README.md)。

<details>
<summary>展开本地检索、SQL 回放与编排评测命令</summary>

本地评测将 `docker/mysql/dw.sql` 的种子数据导入 SQLite，Qdrant 用内存模式，embedding 用本地 BGE（ONNX）。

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

</details>

## 来源与许可

- 上游教程：<https://github.com/didilili/ai-agents-from-zero>
- 上游项目：<https://github.com/didilili/shopkeeper-agent>
- 许可证：MIT；来源、版权与许可见 [NOTICE](NOTICE)。
