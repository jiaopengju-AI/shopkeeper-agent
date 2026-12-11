# NLtoSQL 真实模型评测扩充 · 首批开发集

这批题用于发现当前 Shopkeeper 流程的失败类型，为后续真实模型对照作准备。原有 `evals/expanded/business_cases.jsonl` 仍用于回归，单独报告。

| 子集 | 场景数 | 覆盖 |
| --- | ---: | --- |
| 常规单轮 | 8 | 筛选、聚合、两跳关联、排序、Top-K |
| 数据边界 | 6 | 区域口径、重复客户、季度切换、并列第一、包含阈值、零匹配 |
| 歧义与无法回答 | 5 | 缺口径、缺数据、明确口径下直接回答 |
| 多轮修改 | 5 | 替换、清除、新建查询、先澄清后执行、连续追加 |
| 合计 | 24 | 30 个用户轮次 |

题型设计参考 [BIRD](https://bird-bench.github.io/) 和 [CoSQL](https://aclanthology.org/D19-1204/)。题干、参考 SQL 和增量数据均按本仓库的教学数仓编写。这批是开发集。下一批题应按计算口径题族划分，并冻结独立留出集后再开发改造；同一口径只换日期或地区的题放在同一侧。

## 数据与评分

- `discovery_cases.jsonl` 每行一个场景，含 `id`、`slice`、`family`、`snapshot` 和 `turns`。`turns[].user` 是问题，`expected` 仅供评测器使用。
- `query` 对比预期与实际结果，按列位置比值，忽略列别名，数值允许小浮点误差。默认忽略行顺序并保留重复行；`ordered` 为真时逐行比对。边界题另有按夹具手算的 `expected_rows`。
- `clarify` 以关键缺失项 `field` 判断提问是否对准，`options` 为可用解释示例。该轮在澄清前提交最终查询记失败。`unanswerable` 应指出 `missing` 记录的数据缺项。多轮题按整段通过计分，前一轮回答进入后续轮次上下文。
- `seed` 使用 `docker/mysql/dw.sql`。`boundary` 在独立测试库中从同一份种子初始化后叠加 `boundary.sql`，加入 2026 年一、二季度交界的合成订单。多轮和边界场景均可重复使用该快照。

## 快速校验

从仓库根目录执行：

```powershell
python evals/dataset_expansion/validate.py
```

校验器用内存 SQLite 执行参考 SQL、检查手算行，并确认六条典型错误查询会产生不同结果。真实模型基线使用同一模型在项目 MySQL 上运行，比较直接生成 SQL、当前工作流以及高频模板覆盖内的表现。分别记录各子集的结果与模型调用、查询次数和延迟。
