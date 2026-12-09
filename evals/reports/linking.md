# 检索评测（schema linking）

- 数据：26 条问句（easy 5 / medium 15 / hard 6）
- 索引：字段/指标按 name + description + alias 建入口（与线上构建逻辑同一份代码）
- 三臂：词面 BM25 / 向量 BGE-small-zh(ONNX) + Qdrant 内存模式 / RRF 混合
- 口径：gold 只统计业务列，join 键单独统计；取值召回用 BM25 近似 ES

| 臂 | Recall@5 | Recall@10 | MRR | 表召回@3 | 指标召回@3 | join 键召回 |
|---|---|---|---|---|---|---|
| lexical | 0.6090 | 0.6923 | 0.7783 | 0.9231 | 1.0000 | 0.5875 |
| dense | 0.5513 | 0.8013 | 0.7086 | 0.9103 | 1.0000 | 0.5938 |
| hybrid | 0.6603 | 0.8205 | 0.7148 | 0.9551 | 1.0000 | 0.7250 |

取值召回（原词）：0.3333　取值召回（归一化）：0.7500　共 12 条

## 失败案例（混合臂前 10 名未覆盖）

- L01「统计华北地区的销售总额」缺：fact_order.order_amount
- L04「黄金会员购买了哪些商品」缺：dim_customer.member_level
- L05「各品牌的 GMV 排名前三」缺：fact_order.order_amount
- L08「2025年第一季度各品类的销量」缺：dim_date.quarter
- L10「订单数量最多的商品」缺：dim_product.product_name
- L14「北京地区的 GMV」缺：fact_order.order_amount
- L15「黄金会员在华东的消费金额」缺：dim_customer.member_level
- L18「手机数码品类卖了多少件」缺：fact_order.order_quantity
- L24「今年的 GMV 是多少」缺：fact_order.order_amount, dim_date.year
