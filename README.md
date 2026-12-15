# Shopkeeper · 电商数仓智能问数

用自然语言查询订单、商品和客户数据，查看销售汇总、区域对比和会员消费表现。支持只读查询、进度展示和多轮追问。

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-NL2SQL-1C3C3C)
![License](https://img.shields.io/badge/License-MIT-green)

[应用场景](#应用场景) · [模型测试](#模型测试) · [问数首页](#问数首页) · [来源与许可](#来源与许可)

![Shopkeeper 问数结果](docs/images/shopkeeper-agent-query-result.jpg)

## 应用场景

> 华北地区的销售总额是多少？按品牌分别统计，哪些品牌贡献最高？

- **经营分析**　查询销售额、订单量与商品销量，按地区、品类或会员等级比较。
- **跨表查询**　支持把订单金额与客户、商品、地区等信息放在同一张结果表中。
- **口径澄清**　开启可选的问数判断功能后，遇到“高价值客户有多少人”这类问题，可以先追问高价值的定义。
- **数据边界**　当用户询问退款率而数仓缺少退款记录时，可提示缺失的信息。查询限于授权表的只读访问。

## 模型测试

在仓库根目录的 `.env` 中配置 OpenAI 兼容服务的 `OPENAI_BASE_URL`、`OPENAI_API_KEY` 和模型名 `LLM_QWEN_MAX`。请勿提交密钥。测试会将示例问题与相关上下文发送至指定服务，可能消耗额度。

另将 `EVAL_BGE_MODEL` 指向包含 `model.onnx` 和 `tokenizer.json` 的 BGE-small-zh-v1.5 目录。

```bash
uv sync --extra eval
uv run --extra eval python -m evals.live
```

单独测试时，在命令末尾添加 `--case` 和场景名。

| 场景 | 测试入口 |
| :-- | :-- |
| 跨表统计 | `--case join` |
| 会员条件筛选 | `--case filter` |
| 业务口径澄清 | `--case clarify` |
| 数据缺失判断 | `--case missing` |

[查看测试入口](evals/live.py) · 默认运行全部场景，任一场景失败时返回非零退出码。

## 问数首页

![Shopkeeper 问数首页](docs/images/shopkeeper-agent-home.jpg)

## 来源与许可

基于 [didilili/shopkeeper-agent](https://github.com/didilili/shopkeeper-agent) 与 [配套教程](https://github.com/didilili/ai-agents-from-zero) 二次开发。本仓库的改进涵盖元数据检索、只读查询保护、错误修正与可回答性判断。

项目采用 [MIT 许可证](LICENSE)，来源与版权说明见 [NOTICE](NOTICE)。
