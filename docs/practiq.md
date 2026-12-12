# 可回答性路由实验

参考 [PRACTIQ（NAACL 2025）](https://aclanthology.org/2025.naacl-long.13/) 的分类与澄清后查询任务。这里将九类简化为三种动作，额外检查教学库的部分指标依赖。

## 如何对照

在启动后端之前设置 PowerShell 环境变量，例如 `$env:SHOPKEEPER_ANSWERABILITY="checked"`。每次切换后重启后端。

| 值 | 行为 |
| --- | --- |
| off（默认） | 沿用原查询路径，生成及纠错出口均处理完整 SQL 围栏 |
| classify | 多一次独立分类，返回 query、clarify 或 unanswerable |
| checked | 同一分类结果再检查模型列出的标准指标是否具备必要字段 |

非查询动作通过同名 SSE 事件携带 message 并结束。网页将紧接着的输入与原问题、追问一起提交。清空对话或点击示例可重新开始。没有服务端会话持久化。
分类 JSON 无效时停止并报错。依赖规则只适配 docker/mysql/dw.sql，换库前应更新目录及指标映射。模型未提取或未规范化的指标仍可能漏判。

## 离线验证

- `python -m unittest discover -s tests` 检查路由、模型输出处理、字段目录与守卫。
- `python evals/dataset_expansion/validate.py --probes` 独立检查专项集。
- 前端在 exFAT 上使用 `pnpm install --node-linker=hoisted --frozen-lockfile`，然后执行 TypeScript 检查和 Vite 构建。

原始评测脚本仅识别 result/error，跑线上模型对照前需让评测器消费两类新事件，并为分类节点注入同一评测模型。按模式隔离输出文件，不能复用旧缓存。原 80 场景和 24 个专项场景分开报告，40 个留出场景仅在方案冻结后使用。
