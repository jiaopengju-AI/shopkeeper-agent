# NLtoSQL 真实模型评测扩充

本题库包含 120 个中文电商问数场景和 154 个用户轮次。原有 `evals/expanded/business_cases.jsonl` 仍用于开发回归，其成绩单独报告。

| 子集 | 开发 | 留出 | 合计 | 覆盖 |
| --- | ---: | ---: | ---: | --- |
| 常规单轮 | 20 | 10 | 30 | 过滤、多个维表、聚合、集合、排序 |
| 数据边界 | 20 | 10 | 30 | 季度边界、关联粒度、去重、无数据分组、并列 |
| 歧义与无法回答 | 20 | 10 | 30 | 口径澄清、缺少事实、可直接回答的对照 |
| 多轮修改 | 20 | 10 | 30 | 条件替换、清除、撤销、追问、澄清后续跑 |
| 合计 | 80 | 40 | 120 | 对话按场景计数，每轮另计 |

题型参考 [BIRD](https://bird-bench.github.io/) 和 [CoSQL](https://aclanthology.org/D19-1204/)。题干、标注、参考 SQL 和测试数据按本仓库教学数仓编写。首批 24 个场景在 `discovery_cases.jsonl`，随后新增的 56 个开发场景在 `development_cases.jsonl`，40 个留出场景在 `holdout_cases.jsonl`。同一已标注题族只进入一个分组。开发时使用前两个文件，选定方案后再跑留出集。

每类留出集的 10 个场景用于首轮回归检查，一道题会改变该子集成绩 10 个百分点。总成绩和各类别均应带分子、分母，报告同题前后发生改善或退步的数量。若需要验证几个百分点的提升，应扩充独立留出场景。在同一题上重复运行有助于估计模型波动，对独立题数的估计仍按场景或题族计数。

## 数据与评分

- 每行一个场景，含 `id`、`slice`、`family`、`snapshot` 和 `turns`。开发种子文件的分组由文件名确定。题目中的 `expected` 是评测标注。
- `query` 比较结果值，忽略列别名，数值允许小浮点误差。默认忽略行顺序并保留重复行，`ordered` 为真时逐行比对。30 道专门的数据边界题带可核对的 `expected_rows`。
- `clarify` 看提问是否覆盖 `field` 记录的分歧。`options` 提供可用解释示例。澄清前直接交付查询结果记失败。`unanswerable` 看回复是否明确指出 `missing` 里的数据缺项。
- 多轮题按整段通过计分，将本轮实际回复进入下一轮上下文。替换、清除和撤销分别检查。按场景重置应用状态。
- `seed` 使用 `docker/mysql/dw.sql`。`boundary` 在独立测试库基于同一份种子叠加 `boundary.sql`，加入 2026 年一、二季度交界的合成订单。

## 快速校验

从仓库根目录执行：

```powershell
python evals/dataset_expansion/validate.py
```

校验器用内存 SQLite 执行参考 SQL、验证边界题结果、确认 13 条典型错误查询会产生不同结果，并检查已标注题族的分组。真实基线将使用项目 MySQL 与真实模型，对比直接生成 SQL、当前工作流，以及固定模板的覆盖率和覆盖内正确率。离线校验的统计用于检查题库。

## 可回答性专项开发集

单独运行 `python evals/dataset_expansion/validate.py --probes`，只读取 answerability_dev.jsonl。
P01–P24 为手工构造的中文电商场景，依次按指标、比较基准、数据缺失、明确口径、空结果与缺字段、澄清恢复分组，每组四题。
共 28 轮，含 12 次澄清、6 次说明缺数据、10 次查询。不并入原 80 个开发场景或 40 个留出场景。
仅向模型提供用户文本和实际对话历史。澄清必须问到对应字段，选项为示例。缺数据需准确指出缺失信息。
P21–P24 须先正确澄清，再按预设用户回复继续，查询结果与参考 SQL 一致才算整段通过。离线校验只检查标注与 SQL。

## MySQL 可回答性对照

在包含决策节点的功能分支上使用。需要本地 MySQL 5.7 的命令行工具、项目虚拟环境、本机 BGE 及已授权的模型配置。
评测器向外部模型发送教学题、元数据和实际历史。下例指向新的结果目录，重复运行同一模式会续跑。仅使用 dev 和 probes，不读取留出集。

```powershell
$env:SHOPKEEPER_OUTPUT = Join-Path (Get-Location) 'evals/results/answerability'
$env:SHOPKEEPER_MODEL = 'glm-4-flash'
$env:SHOPKEEPER_CONCURRENCY = '3'
$env:SHOPKEEPER_TAG = 'v2_'
$env:SHOPKEEPER_HTTP_TIMEOUT = '110'
foreach ($suite in 'dev','probes') {
    $env:SHOPKEEPER_SUITE = $suite
    foreach ($mode in 'off','classify','checked') {
        $env:SHOPKEEPER_ANSWERABILITY = $mode
        ./evals/dataset_expansion/run_local_mysql.ps1 -Arm workflow -Port 43342
    }
}
python evals/dataset_expansion/summarize_decisions.py $env:SHOPKEEPER_OUTPUT
```

按请求体哈希复用同目录 calls 下的完整模型回复。更换模型服务或做独立重复实验请换空目录。换提示词或代码后重算所有题也应换目录或标签。
汇总脚本默认读取 v2_ 和 glm-4-flash。动作相符的非查询题需在输出目录 review.json 以题号和轮次、完整回复为两级键，记录 true 或 false。pending 清零前不得引用最终分数。多轮必须所有轮均正确。

复核结束后运行 `python evals/dataset_expansion/summarize_decisions.py $env:SHOPKEEPER_OUTPUT`。其中 missing 行按原始 unanswerable 标签选取全部缺数据轮次，returned 为返回查询结果数，explained 为正确说明缺项数。该事后分析覆盖开发集 10 轮与专项集 6 轮，不包含留出集。
